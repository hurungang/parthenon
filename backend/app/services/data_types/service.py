"""DataTypeService — registry CRUD for AgentDataType.

The service is the single write path for a data type's **canonical definition**
(``schema``), its **guided projection** (``fields``) and its **child-reference
projection**. The definition is authoritative: when a caller supplies it, the
projection is regenerated from it; when a caller supplies only guided fields, the
definition is derived from them. Both views are written in the caller's
transaction, so a rejected definition leaves no partially written row.

The definition is stored on the model as ``schema`` (aliased to ``schema`` on
the wire); this module also uses the keyword name ``schema`` for clarity.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field as dataclass_field
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agent_data_type import AgentDataType, AgentDataTypeChildReference
from app.db.models.agents import AgentType
from app.services.data_types import schema_canonicalizer as canonical
from app.services.data_types.child_references import (
    ChildReferenceError,
    ChildReferenceService,
)

logger = logging.getLogger(__name__)


class DataTypeNotFoundError(Exception):
    """Raised when a data type is not found."""


class DataTypeConflictError(Exception):
    """Raised when deletion is blocked by referencing resources.

    ``referencing_types`` keeps the pre-change shape (output agent types) for
    existing callers; ``dependents`` carries every named dependent class used by
    the extended delete dialog.
    """

    def __init__(
        self,
        message: str,
        referencing_types: list[dict[str, Any]] | None = None,
        dependents: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.referencing_types = referencing_types or []
        self.dependents = dependents or {}
        super().__init__(message)

    @property
    def parent_data_types(self) -> list[dict[str, Any]]:
        return self.dependents.get("parent_data_types", [])

    @property
    def input_agent_types(self) -> list[dict[str, Any]]:
        return self.dependents.get("input_agent_types", [])

    @property
    def output_agent_types(self) -> list[dict[str, Any]]:
        return self.dependents.get("output_agent_types", [])

    @property
    def decision_tools(self) -> list[dict[str, Any]]:
        return self.dependents.get("decision_tools", [])


class DataTypeDuplicateError(Exception):
    """Raised when creating a data type with a duplicate name or slug."""


class DataTypeValidationError(Exception):
    """Raised when a supplied definition violates the registry rules."""

    def __init__(self, problems: list[canonical.SchemaProblem] | str) -> None:
        if isinstance(problems, str):
            problems = [canonical.SchemaProblem(None, problems)]
        self.problems = list(problems)
        message = "; ".join(
            f"{p.field}: {p.message}" if p.field else p.message for p in self.problems
        )
        super().__init__(message or "Invalid data type definition")


@dataclass
class DataTypeSaveResult:
    """Outcome of a create/update: the row plus edit-time warnings."""

    data_type: AgentDataType
    dependent_parents: list[dict[str, Any]] = dataclass_field(default_factory=list)


class DataTypeService:
    """Service layer for AgentDataType CRUD operations."""

    def __init__(self) -> None:
        self._children = ChildReferenceService()

    # ── definition resolution ──────────────────────────────────────────────

    @staticmethod
    def _resolve_write_definition(
        schema: dict[str, Any] | None,
        fields: list[dict[str, Any]] | None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        """Resolve the authoritative definition and its projection.

        Canonical ``schema`` wins when supplied; otherwise the definition is
        derived from guided ``fields``. Raises ``DataTypeValidationError`` for
        anything the product cannot represent.
        """
        if schema is not None:
            # Strip validation keywords the product never enforces — the
            # stored definition is fully editable in both editor views.
            schema = canonical.strip_unsupported_keywords(schema)
            problems = canonical.validate_schema(schema)
            if problems:
                raise DataTypeValidationError(problems)
            projected = canonical.schema_to_fields(schema)
            representable = canonical.is_guided_representable(schema)
            return schema, projected, representable

        if fields is None:
            raise DataTypeValidationError("At least one field is required")

        try:
            derived = canonical.fields_to_schema(fields, strict=True)
        except canonical.SchemaDefinitionError as exc:
            raise DataTypeValidationError(exc.problems) from exc
        # Normalise the projection through the definition so the stored fields
        # are exactly what the definition projects to.
        projected = canonical.schema_to_fields(derived)
        representable = canonical.is_guided_representable(derived)
        return derived, projected, representable

    # ── create / read / update ─────────────────────────────────────────────

    async def create(
        self,
        db: AsyncSession,
        name: str,
        slug: str,
        description: str | None,
        fields: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> DataTypeSaveResult:
        """Create a new data type from either editor view.

        Raises:
            DataTypeDuplicateError: name or slug already exists in the tenant.
            DataTypeValidationError: the definition is invalid/not representable.
        """
        definition, projection, representable = self._resolve_write_definition(
            schema, fields
        )

        existing = await db.execute(
            select(AgentDataType).where(
                or_(AgentDataType.name == name, AgentDataType.slug == slug),
                AgentDataType.tenant_id == tenant_id,
            )
        )
        existing_dt = existing.scalar_one_or_none()
        if existing_dt:
            if existing_dt.name == name:
                raise DataTypeDuplicateError(
                    f"A data type with name '{name}' already exists"
                )
            raise DataTypeDuplicateError(
                f"A data type with slug '{slug}' already exists"
            )

        data_type = AgentDataType(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            name=name,
            slug=slug,
            description=description,
            schema=definition,
            schema_version=canonical.SCHEMA_VERSION_AUTHORED,
            is_guided_representable=representable,
            fields=projection,
        )

        specs = canonical.extract_child_references(definition)
        # Validate before writing anything: a rejection leaves no row behind.
        try:
            await self._children.assert_insertable(db, data_type, specs, tenant_id)
        except ChildReferenceError as exc:
            raise DataTypeValidationError(exc.problems) from exc

        db.add(data_type)
        await db.flush()
        await self._children.sync_for_parent(db, data_type, specs, tenant_id=tenant_id)
        await db.refresh(data_type)
        logger.info("Created data type %s (name=%s)", data_type.id, name)
        return DataTypeSaveResult(data_type=data_type)

    async def get(self, db: AsyncSession, id: uuid.UUID) -> AgentDataType | None:
        """Get a data type by ID."""
        return await db.get(AgentDataType, id)

    async def update(
        self,
        db: AsyncSession,
        id: uuid.UUID,
        name: str | None = None,
        slug: str | None = None,
        description: str | None = None,
        fields: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> DataTypeSaveResult:
        """Update a data type, regenerating its projection when a definition is supplied.

        Raises:
            DataTypeNotFoundError: the data type does not exist.
            DataTypeDuplicateError: the new name or slug conflicts.
            DataTypeValidationError: the definition or child rules are invalid.
        """
        data_type = await db.get(AgentDataType, id)
        if not data_type:
            raise DataTypeNotFoundError(f"Data type {id} not found")

        # Name/slug uniqueness (tenant-scoped, unchanged behaviour).
        if name is not None and name != data_type.name:
            existing = await db.execute(
                select(AgentDataType).where(
                    AgentDataType.name == name,
                    AgentDataType.tenant_id == tenant_id,
                    AgentDataType.id != id,
                )
            )
            if existing.scalar_one_or_none():
                raise DataTypeDuplicateError(
                    f"A data type with name '{name}' already exists"
                )

        if slug is not None and slug != data_type.slug:
            existing = await db.execute(
                select(AgentDataType).where(
                    AgentDataType.slug == slug,
                    AgentDataType.tenant_id == tenant_id,
                    AgentDataType.id != id,
                )
            )
            if existing.scalar_one_or_none():
                raise DataTypeDuplicateError(
                    f"A data type with slug '{slug}' already exists"
                )

        definition = projection = representable = None
        specs: list[canonical.ChildReferenceSpec] | None = None
        if schema is not None or fields is not None:
            definition, projection, representable = self._resolve_write_definition(
                schema, fields
            )
            specs = canonical.extract_child_references(definition)
            effective_tenant = (
                data_type.tenant_id if data_type.tenant_id is not None else tenant_id
            )
            try:
                await self._children.assert_insertable(
                    db, data_type, specs, effective_tenant
                )
            except ChildReferenceError as exc:
                raise DataTypeValidationError(exc.problems) from exc

        # Dependent parents are returned to the caller so the UI can warn that
        # editing this child affects every parent that references it.
        dependent_parents = await self._get_dependent_parents(db, id)

        # All validation passed — mutate in place, then rewrite the projection.
        if name is not None:
            data_type.name = name
        if slug is not None:
            data_type.slug = slug
        if description is not None:
            data_type.description = description
        if definition is not None:
            data_type.schema = definition
            data_type.schema_version = canonical.SCHEMA_VERSION_AUTHORED
            data_type.is_guided_representable = bool(representable)
            data_type.fields = projection

        await db.flush()
        if specs is not None:
            effective_tenant = (
                data_type.tenant_id if data_type.tenant_id is not None else tenant_id
            )
            await self._children.sync_for_parent(
                db, data_type, specs, tenant_id=effective_tenant
            )
        await db.refresh(data_type)
        logger.info("Updated data type %s (name=%s)", id, data_type.name)
        return DataTypeSaveResult(
            data_type=data_type, dependent_parents=dependent_parents
        )

    # ── delete ─────────────────────────────────────────────────────────────

    async def delete(self, db: AsyncSession, id: uuid.UUID) -> None:
        """Delete a data type.

        Deletion is blocked when the data type is referenced as a child by a
        parent data type, as an input contract, as an output contract, or by a
        decision tool. Removing a parent deletes only its own child-reference
        rows; the child data type survives.

        Raises:
            DataTypeNotFoundError: the data type does not exist.
            DataTypeConflictError: named dependents reference it.
        """
        data_type = await db.get(AgentDataType, id)
        if not data_type:
            raise DataTypeNotFoundError(f"Data type {id} not found")

        dependents = await self._children.list_dependents(db, id)
        if any(dependents.values()):
            raise DataTypeConflictError(
                self._build_delete_message(data_type.name, dependents),
                referencing_types=dependents.get("output_agent_types", []),
                dependents=dependents,
            )

        # Deleting a parent removes only its own child rows (the projection's
        # parent-side FK cascades in PostgreSQL; explicit deletion keeps SQLite
        # and future engines consistent without trusting FK enforcement).
        await db.execute(
            delete(AgentDataTypeChildReference).where(
                AgentDataTypeChildReference.parent_data_type_id == id
            )
        )
        await db.delete(data_type)
        await db.flush()
        logger.info("Deleted data type %s (name=%s)", id, data_type.name)

    @staticmethod
    def _build_delete_message(name: str, dependents: dict[str, list[dict[str, Any]]]) -> str:
        parts: list[str] = []

        parents = dependents.get("parent_data_types", [])
        if parents:
            descriptors = []
            for parent in parents:
                fields = ", ".join(
                    f["field_name"] + ("[]" if f.get("is_list") else "")
                    for f in parent.get("fields", [])
                )
                descriptors.append(f"{parent['name']} ({fields})")
            parts.append(
                f"{len(parents)} parent data type(s): " + ", ".join(descriptors)
            )

        for key, label in (
            ("input_agent_types", "input agent type(s)"),
            ("output_agent_types", "output agent type(s)"),
            ("decision_tools", "decision tool(s)"),
        ):
            entries = dependents.get(key, [])
            if entries:
                parts.append(
                    f"{len(entries)} {label}: "
                    + ", ".join(entry["name"] for entry in entries)
                )

        return f"Cannot delete data type '{name}': referenced by " + "; ".join(parts)

    # ── listing / usage ────────────────────────────────────────────────────

    async def list(  # noqa: A003
        self,
        db: AsyncSession,
        page: int = 1,
        page_size: int = 20,
        search: str | None = None,
        usage: bool = False,
    ) -> tuple[list[AgentDataType], int]:
        """List data types with pagination and optional search."""
        query = select(AgentDataType)

        if search:
            query = query.where(
                or_(
                    AgentDataType.name.ilike(f"%{search}%"),
                    AgentDataType.slug.ilike(f"%{search}%"),
                    AgentDataType.description.ilike(f"%{search}%"),
                )
            )

        count_query = select(func.count()).select_from(query.subquery())
        count_result = await db.execute(count_query)
        total = count_result.scalar_one()

        query = (
            query.order_by(AgentDataType.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        result = await db.execute(query)
        items = list(result.scalars().all())

        return items, total

    async def get_by_slug(
        self, db: AsyncSession, slug: str, tenant_id: uuid.UUID | None = None
    ) -> AgentDataType | None:
        """Get a data type by its slug (tenant-scoped when a tenant is active)."""
        result = await db.execute(
            select(AgentDataType).where(
                AgentDataType.slug == slug,
                AgentDataType.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def count_usage(self, db: AsyncSession, id: uuid.UUID) -> int:
        """Count how many agent types use a data type as their output contract."""
        result = await db.execute(
            select(func.count())
            .select_from(AgentType)
            .where(AgentType.output_data_type_id == id)
        )
        return result.scalar_one()

    async def get_usage(
        self, db: AsyncSession, id: uuid.UUID
    ) -> dict[str, Any]:
        """Expanded usage for one data type (drives the delete dialog)."""
        usage_map = await self.get_usage_map(db, [id])
        return usage_map.get(
            id,
            {
                "referencing_agent_types": [],
                "output_agent_types": [],
                "input_agent_types": [],
                "parent_data_types": [],
                "decision_tools": [],
                "child_references": [],
                "total_dependents": 0,
            },
        )

    async def get_usage_map(
        self, db: AsyncSession, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Batch expanded usage for the list endpoint (no N+1 per row)."""
        if not ids:
            return {}

        usage: dict[uuid.UUID, dict[str, Any]] = {
            data_type_id: {
                "referencing_agent_types": [],
                "output_agent_types": [],
                "input_agent_types": [],
                "parent_data_types": [],
                "decision_tools": [],
                "child_references": [],
                "total_dependents": 0,
            }
            for data_type_id in ids
        }

        # Child rows where these data types are the parent.
        child_rows = await db.execute(
            select(
                AgentDataTypeChildReference.parent_data_type_id,
                AgentDataTypeChildReference.id,
                AgentDataTypeChildReference.field_name,
                AgentDataTypeChildReference.is_list,
                AgentDataTypeChildReference.child_data_type_id,
                AgentDataType.name,
                AgentDataType.slug,
            )
            .join(
                AgentDataType,
                AgentDataType.id == AgentDataTypeChildReference.child_data_type_id,
            )
            .where(AgentDataTypeChildReference.parent_data_type_id.in_(ids))
            .order_by(AgentDataTypeChildReference.field_name)
        )
        for (
            parent_id,
            ref_id,
            field_name,
            is_list,
            child_id,
            child_name,
            child_slug,
        ) in child_rows.fetchall():
            usage[parent_id]["child_references"].append(
                {
                    "id": ref_id,
                    "field_name": field_name,
                    "is_list": bool(is_list),
                    "child_data_type_id": child_id,
                    "child_data_type_name": child_name,
                    "child_data_type_slug": child_slug,
                }
            )

        # Parents that reference these data types as a child.
        parent_rows = await db.execute(
            select(
                AgentDataTypeChildReference.child_data_type_id,
                AgentDataTypeChildReference.parent_data_type_id,
                AgentDataTypeChildReference.field_name,
                AgentDataTypeChildReference.is_list,
                AgentDataType.name,
            )
            .join(
                AgentDataType,
                AgentDataType.id == AgentDataTypeChildReference.parent_data_type_id,
            )
            .where(AgentDataTypeChildReference.child_data_type_id.in_(ids))
            .order_by(AgentDataType.name, AgentDataTypeChildReference.field_name)
        )
        parents: dict[tuple[uuid.UUID, uuid.UUID], dict[str, Any]] = {}
        for child_id, parent_id, field_name, is_list, parent_name in parent_rows.fetchall():
            key = (child_id, parent_id)
            entry = parents.setdefault(
                key,
                {"id": str(parent_id), "name": parent_name, "fields": []},
            )
            entry["fields"].append(
                {"field_name": field_name, "is_list": bool(is_list)}
            )
        for (child_id, _), entry in parents.items():
            usage[child_id]["parent_data_types"].append(entry)

        # Agent types: output and input contracts.
        agent_rows = await db.execute(
            select(
                AgentType.id,
                AgentType.name,
                AgentType.output_data_type_id,
                AgentType.input_data_type_id,
            ).where(
                or_(
                    AgentType.output_data_type_id.in_(ids),
                    AgentType.input_data_type_id.in_(ids),
                )
            )
        )
        seen_output: set[tuple[uuid.UUID, uuid.UUID]] = set()
        seen_input: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for agent_id, agent_name, output_id, input_id in agent_rows.fetchall():
            consumer = {"id": str(agent_id), "name": agent_name}
            if output_id in usage and (output_id, agent_id) not in seen_output:
                seen_output.add((output_id, agent_id))
                usage[output_id]["output_agent_types"].append(consumer)
                usage[output_id]["referencing_agent_types"].append(consumer)
            if input_id in usage and (input_id, agent_id) not in seen_input:
                seen_input.add((input_id, agent_id))
                usage[input_id]["input_agent_types"].append(consumer)

        # Decision tools.
        from app.db.models.decision_tools import DecisionTool

        decision_rows = await db.execute(
            select(
                DecisionTool.id,
                DecisionTool.name,
                DecisionTool.input_data_type_id,
                DecisionTool.output_data_type_id,
            ).where(
                or_(
                    DecisionTool.input_data_type_id.in_(ids),
                    DecisionTool.output_data_type_id.in_(ids),
                )
            )
        )
        seen_decisions: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for tool_id, tool_name, input_id, output_id in decision_rows.fetchall():
            consumer = {"id": str(tool_id), "name": tool_name}
            for data_type_id in (input_id, output_id):
                if data_type_id in usage and (data_type_id, tool_id) not in seen_decisions:
                    seen_decisions.add((data_type_id, tool_id))
                    usage[data_type_id]["decision_tools"].append(consumer)

        for entry in usage.values():
            entry["total_dependents"] = (
                len(entry["parent_data_types"])
                + len(entry["input_agent_types"])
                + len(entry["output_agent_types"])
                + len(entry["decision_tools"])
            )
        return usage

    async def count_child_references(
        self, db: AsyncSession, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """Batch child-reference counts where these data types are parents."""
        if not ids:
            return {}
        result = await db.execute(
            select(
                AgentDataTypeChildReference.parent_data_type_id,
                func.count(),
            )
            .where(AgentDataTypeChildReference.parent_data_type_id.in_(ids))
            .group_by(AgentDataTypeChildReference.parent_data_type_id)
        )
        counts = {data_type_id: 0 for data_type_id in ids}
        for parent_id, count in result.fetchall():
            counts[parent_id] = int(count)
        return counts

    async def _get_dependent_parents(
        self, db: AsyncSession, id: uuid.UUID
    ) -> list[dict[str, Any]]:
        """Parents that reference ``id`` as a child (edit-time warning)."""
        dependents = await self._children.list_dependents(db, id)
        return dependents.get("parent_data_types", [])

    # ── drift reconcile / repair ───────────────────────────────────────────

    async def reconcile_projections(
        self,
        db: AsyncSession,
        *,
        repair: bool = True,
        data_type_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Detect (and optionally repair) projection drift from the definition.

        The canonical definition is authoritative: a repair regenerates the
        guided projection and child rows from it, never the other way round.
        Rows with no canonical definition (pre-change rows not yet saved) are
        reported separately and are never rewritten by this path.

        Args:
            db: Database session.
            repair: When true, rewrite drifted projections in this transaction.
            data_type_id: Restrict the scan to one data type.

        Returns:
            A report with ``checked``, ``drifting_count``, ``drifted``,
            ``repaired``, ``pre_change``, ``invalid`` and ``errors`` entries.
        """
        query = select(AgentDataType)
        if data_type_id is not None:
            query = query.where(AgentDataType.id == data_type_id)
        result = await db.execute(query.order_by(AgentDataType.name))
        rows = list(result.scalars().all())

        report: dict[str, Any] = {
            "checked": len(rows),
            "drifting_count": 0,
            "drifted": [],
            "repaired": [],
            "pre_change": [],
            "invalid": [],
            "errors": [],
        }

        for data_type in rows:
            if not isinstance(data_type.schema, dict) or not data_type.schema:
                report["pre_change"].append(
                    {"id": str(data_type.id), "name": data_type.name}
                )
                continue

            problems = canonical.validate_schema(data_type.schema)
            if problems:
                report["invalid"].append(
                    {
                        "id": str(data_type.id),
                        "name": data_type.name,
                        "problems": [p.as_dict() for p in problems],
                    }
                )
                continue

            drift = canonical.detect_projection_drift(
                data_type.schema, data_type.fields
            )
            representable = canonical.is_guided_representable(data_type.schema)

            existing_rows = await self._children.list_child_rows(db, data_type.id)
            specs = canonical.extract_child_references(data_type.schema)
            existing_signature = sorted(
                (row.field_name, str(row.child_data_type_id), bool(row.is_list))
                for row in existing_rows
            )
            expected_signature = sorted(
                (spec.field_name, str(spec.child_data_type_id), spec.is_list)
                for spec in specs
            )
            child_drift = existing_signature != expected_signature
            representability_drift = (
                bool(data_type.is_guided_representable) != representable
            )

            if not drift.drifted and not child_drift and not representability_drift:
                continue

            entry = {
                "id": str(data_type.id),
                "name": data_type.name,
                "differences": [
                    {
                        "field": difference.field,
                        "kind": difference.kind,
                        "definition_value": difference.definition_value,
                        "projection_value": difference.projection_value,
                    }
                    for difference in drift.differences
                ],
                "child_reference_drift": child_drift,
                "representability_drift": representability_drift,
            }
            report["drifted"].append(entry)

            if not repair:
                continue
            try:
                await self._children.assert_insertable(
                    db, data_type, specs, data_type.tenant_id
                )
            except ChildReferenceError as exc:
                report["errors"].append(
                    {
                        **entry,
                        "problems": [p.as_dict() for p in exc.problems],
                    }
                )
                continue

            data_type.fields = drift.expected_fields
            data_type.is_guided_representable = representable
            await self._children.sync_for_parent(
                db, data_type, specs, tenant_id=data_type.tenant_id
            )
            report["repaired"].append(entry)

        report["drifting_count"] = len(report["drifted"])
        if repair and report["repaired"]:
            await db.flush()
        return report

    # ── legacy helpers (kept for compatibility) ────────────────────────────

    async def _get_referencing_agent_types(
        self, db: AsyncSession, id: uuid.UUID
    ) -> list[dict[str, Any]]:
        """Agent types that reference this data type as their output contract."""
        result = await db.execute(
            select(AgentType.id, AgentType.name).where(
                AgentType.output_data_type_id == id
            )
        )
        return [{"id": str(row[0]), "name": row[1]} for row in result.fetchall()]

    async def _get_referencing_decision_tools(
        self, db: AsyncSession, id: uuid.UUID
    ) -> list[dict[str, Any]]:
        """Decision tools whose input/output contract references this type."""
        from app.db.models.decision_tools import DecisionTool

        result = await db.execute(
            select(DecisionTool.id, DecisionTool.name).where(
                (DecisionTool.input_data_type_id == id)
                | (DecisionTool.output_data_type_id == id)
            )
        )
        return [{"id": str(row[0]), "name": row[1]} for row in result.fetchall()]
