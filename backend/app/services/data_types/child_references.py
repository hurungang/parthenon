"""Child-reference projection service for the data-type registry.

The canonical definition (``AgentDataType.schema``) is the system of record for
a child reference; ``agent_data_type_child_references`` is a derived integrity
projection that is rewritten for one parent at a time on every save. This module
owns the projection rules the database cannot express:

* the child must exist and belong to the **same tenant** as the parent,
* a child data type may not itself have children (one level only),
* a data type may not reference itself,
* one parent may reference a child through several fields, but not twice
  through the same field.

Deletion protection (a referenced child cannot be removed; deleting a parent
removes only its own rows) is enforced by the projection's foreign keys and the
data-type service. Nothing here is hand-editable: callers pass the definition.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agent_data_type import AgentDataType, AgentDataTypeChildReference
from app.services.data_types.schema_canonicalizer import (
    ChildReferenceSpec,
    SchemaProblem,
    extract_child_references,
)


class ChildReferenceError(Exception):
    """Raised when a child reference violates a registry rule.

    Carries the offending field name and the same structured problem shape the
    canonicalizer uses, so API responses can be field-specific.
    """

    def __init__(self, problems: list[SchemaProblem]) -> None:
        self.problems = list(problems)
        message = "; ".join(
            f"{p.field}: {p.message}" if p.field else p.message for p in self.problems
        )
        super().__init__(message or "Invalid child data type reference")


class ChildReferenceService:
    """Validates and rewrites one parent's child-reference projection."""

    async def sync_for_parent(
        self,
        db: AsyncSession,
        parent: AgentDataType,
        specs: list[ChildReferenceSpec],
        tenant_id: uuid.UUID | None = None,
    ) -> list[AgentDataTypeChildReference]:
        """Wholesale, idempotent rewrite of one parent's child rows.

        Must run in the caller's transaction (the data-type service calls it in
        the same transaction that writes the definition). Validation runs before
        any row is touched, so a rejection leaves the previous projection intact.
        """
        effective_tenant = tenant_id if tenant_id is not None else parent.tenant_id
        await self.assert_insertable(db, parent, specs, effective_tenant)

        await db.execute(
            delete(AgentDataTypeChildReference).where(
                AgentDataTypeChildReference.parent_data_type_id == parent.id
            )
        )

        rows: list[AgentDataTypeChildReference] = []
        for spec in specs:
            row = AgentDataTypeChildReference(
                tenant_id=effective_tenant,
                parent_data_type_id=parent.id,
                child_data_type_id=spec.child_data_type_id,
                field_name=spec.field_name,
                is_list=spec.is_list,
            )
            db.add(row)
            rows.append(row)
        if rows:
            await db.flush()
        return rows

    async def sync_from_definition(
        self,
        db: AsyncSession,
        parent: AgentDataType,
        schema: dict[str, Any] | None,
        tenant_id: uuid.UUID | None = None,
    ) -> list[AgentDataTypeChildReference]:
        """Regenerate a parent's child rows from its canonical definition."""
        return await self.sync_for_parent(
            db, parent, extract_child_references(schema), tenant_id=tenant_id
        )

    async def assert_insertable(
        self,
        db: AsyncSession,
        parent: AgentDataType,
        specs: list[ChildReferenceSpec],
        tenant_id: uuid.UUID | None = None,
    ) -> None:
        """Validate a proposed set of child references before writing them."""
        problems: list[SchemaProblem] = []
        effective_tenant = tenant_id if tenant_id is not None else parent.tenant_id

        seen_fields: set[str] = set()
        for spec in specs:
            if spec.field_name in seen_fields:
                problems.append(
                    SchemaProblem(
                        spec.field_name,
                        "Duplicate child reference for this field",
                    )
                )
            seen_fields.add(spec.field_name)

            if spec.child_data_type_id == parent.id:
                problems.append(
                    SchemaProblem(
                        spec.field_name,
                        "A data type cannot reference itself as a child",
                    )
                )
                continue

            child = await db.get(AgentDataType, spec.child_data_type_id)
            if child is None:
                problems.append(
                    SchemaProblem(
                        spec.field_name,
                        "Referenced child data type does not exist",
                    )
                )
                continue

            if child.tenant_id != effective_tenant:
                problems.append(
                    SchemaProblem(
                        spec.field_name,
                        "Referenced child data type belongs to a different tenant",
                    )
                )
                continue

            child_children = await db.execute(
                select(AgentDataTypeChildReference.id)
                .where(
                    AgentDataTypeChildReference.parent_data_type_id
                    == spec.child_data_type_id
                )
                .limit(1)
            )
            if child_children.first() is not None:
                problems.append(
                    SchemaProblem(
                        spec.field_name,
                        "Nested child data types are not supported (one level only)",
                    )
                )

        if problems:
            raise ChildReferenceError(problems)

        if not specs:
            return

        # One level only, mirrored: a data type already used as a child cannot
        # itself gain children.
        used_as_child = await db.execute(
            select(AgentDataTypeChildReference.id)
            .where(AgentDataTypeChildReference.child_data_type_id == parent.id)
            .limit(1)
        )
        if used_as_child.first() is not None:
            raise ChildReferenceError(
                [
                    SchemaProblem(
                        None,
                        "This data type is already used as a child data type and "
                        "cannot reference children itself (one level only)",
                    )
                ]
            )

    async def list_child_rows(
        self, db: AsyncSession, parent_id: uuid.UUID
    ) -> list[AgentDataTypeChildReference]:
        """Return the projection rows where ``parent_id`` is the parent."""
        result = await db.execute(
            select(AgentDataTypeChildReference)
            .where(AgentDataTypeChildReference.parent_data_type_id == parent_id)
            .order_by(AgentDataTypeChildReference.field_name)
        )
        return list(result.scalars().all())

    async def list_dependents(
        self, db: AsyncSession, data_type_id: uuid.UUID
    ) -> dict[str, list[dict[str, Any]]]:
        """Return every dependent class for a data type (named dependents)."""
        from app.db.models.agents import AgentType
        from app.db.models.decision_tools import DecisionTool

        parent_rows = await db.execute(
            select(
                AgentDataTypeChildReference.parent_data_type_id,
                AgentDataTypeChildReference.field_name,
                AgentDataTypeChildReference.is_list,
                AgentDataType.name,
            )
            .join(
                AgentDataType,
                AgentDataType.id == AgentDataTypeChildReference.parent_data_type_id,
            )
            .where(AgentDataTypeChildReference.child_data_type_id == data_type_id)
            .order_by(AgentDataType.name, AgentDataTypeChildReference.field_name)
        )

        parents: dict[str, dict[str, Any]] = {}
        for parent_id, field_name, is_list, parent_name in parent_rows.fetchall():
            entry = parents.setdefault(
                str(parent_id),
                {"id": str(parent_id), "name": parent_name, "fields": []},
            )
            entry["fields"].append(
                {"field_name": field_name, "is_list": bool(is_list)}
            )

        output_rows = await db.execute(
            select(AgentType.id, AgentType.name)
            .where(AgentType.output_data_type_id == data_type_id)
            .order_by(AgentType.name)
        )
        input_rows = await db.execute(
            select(AgentType.id, AgentType.name)
            .where(AgentType.input_data_type_id == data_type_id)
            .order_by(AgentType.name)
        )
        decision_rows = await db.execute(
            select(DecisionTool.id, DecisionTool.name)
            # Decision tools consume a data type as their INPUT only; the
            # legacy output reference is retired and never blocks deletion
            # (its FK is ON DELETE SET NULL).
            .where(DecisionTool.input_data_type_id == data_type_id)
            .order_by(DecisionTool.name)
        )

        return {
            "parent_data_types": list(parents.values()),
            "output_agent_types": [
                {"id": str(row[0]), "name": row[1]}
                for row in output_rows.fetchall()
            ],
            "input_agent_types": [
                {"id": str(row[0]), "name": row[1]}
                for row in input_rows.fetchall()
            ],
            "decision_tools": [
                {"id": str(row[0]), "name": row[1]}
                for row in decision_rows.fetchall()
            ],
        }
