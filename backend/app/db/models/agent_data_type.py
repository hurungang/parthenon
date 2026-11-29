"""SQLAlchemy models for AgentDataType and its child-reference projection."""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class AgentDataType(Base):
    """Central registry of reusable input/output contracts for agent types.

    Each type defines a named collection of typed fields that one or more agent
    types can reference as their input or output contract. Tenant ownership is
    mandatory (no NULL "platform-shared types"); name and slug are unique per
    tenant only — the NULL-tenant global uniqueness variants were retired.
    NOT NULL on ``tenant_id`` is enforced at the database level by migration
    ``b8c9d0e1f2a3``; the ORM column stays nullable for legacy paths.

    Canonical definition vs guided projection
    -----------------------------------------
    ``schema`` is the canonical JSON Schema definition of the data type (the
    supported subset plus a documented child-reference extension). ``fields``
    remains the **guided projection** and is regenerated from ``schema`` on
    every save; it is never hand-authored again.

    Rows created before the ``unified-agent-io-contract`` change have
    ``schema IS NULL`` and carry only ``fields``; readers derive a definition
    from ``fields`` for those rows until they are saved. ``schema_version``
    marks the definition dialect (``1`` is the version backfilled from
    ``fields``), and ``is_guided_representable`` is false when the canonical
    definition exceeds what the guided editor can display.

    The legacy ``fields`` column is deliberately retained in this change (no
    data loss, no flag day for readers); it is the compatibility layer, not a
    second source of truth.
    """

    __tablename__ = "agent_data_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agent_data_types_tenant_name"),
        UniqueConstraint("tenant_id", "slug", name="uq_agent_data_types_tenant_slug"),
        Index("ix_agent_data_types_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Canonical definition (JSON Schema). Nullable so legacy rows carrying only
    # ``fields`` stay readable; the read path derives a definition from
    # ``fields`` when this is NULL, and the row gains a real schema on save.
    schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Definition dialect marker (1 = backfilled-from-fields). Not a schema
    # history and not a version counter.
    schema_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    # False when the canonical definition cannot be fully displayed by the
    # guided editor. The definition is preserved either way — never truncated.
    is_guided_representable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # Guided projection, regenerated from ``schema`` on every save. Legacy rows
    # carry only this column (``schema`` is NULL for them).
    fields: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    agent_types: Mapped[list["AgentType"]] = relationship(
        "AgentType",
        back_populates="output_data_type",
        foreign_keys="AgentType.output_data_type_id",
    )
    input_agent_types: Mapped[list["AgentType"]] = relationship(
        "AgentType",
        back_populates="input_data_type",
        foreign_keys="AgentType.input_data_type_id",
    )
    child_references: Mapped[list["AgentDataTypeChildReference"]] = relationship(
        "AgentDataTypeChildReference",
        back_populates="parent_data_type",
        foreign_keys="AgentDataTypeChildReference.parent_data_type_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    referenced_by: Mapped[list["AgentDataTypeChildReference"]] = relationship(
        "AgentDataTypeChildReference",
        back_populates="child_data_type",
        foreign_keys="AgentDataTypeChildReference.child_data_type_id",
    )

    def __repr__(self) -> str:
        return f"<AgentDataType id={self.id} name={self.name}>"


class AgentDataTypeChildReference(Base):
    """Integrity projection of a one-level child reference between data types.

    A child-bearing field in the parent's canonical definition records the
    child's data type **id** (not its name/slug, so renames never break the
    parent). This table mirrors that edge so the database can enforce
    referential integrity and deletion protection quickly. It is never
    hand-edited: Control Center rewrites a parent's rows wholesale from the
    canonical definition in the same transaction on every save.

    Project convention — scope of DB enforcement
    --------------------------------------------
    This projection supports **referential integrity** (both endpoints must
    exist and share a tenant) and **deletion protection** (a referenced child
    cannot be deleted; deleting a parent removes only its own rows). The
    one-level depth rule, self-reference rejection, and the same-tenant rule
    for authored definitions are enforced by the Control Center application
    layer (``backend/app/services/data_types/child_references.py``) — do not
    assume the projection validates them, and never write these rows outside
    the data-type service.

    Rows are distinguished by ``(parent_data_type_id, field_name)``, so the
    same parent may reference one child through two different fields.
    ``is_list`` records single vs list-of-child; primitive list markers live in
    the canonical definition, not here.
    """

    __tablename__ = "agent_data_type_child_references"
    __table_args__ = (
        UniqueConstraint(
            "parent_data_type_id",
            "field_name",
            name="uq_agent_data_type_child_references_parent_field",
        ),
        Index("ix_agent_data_type_child_references_tenant_id", "tenant_id"),
        Index(
            "ix_agent_data_type_child_references_child_data_type_id",
            "child_data_type_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Must equal the parent's and the child's tenant; the application layer
    # asserts this on write (the DB projection stores it for scoped queries).
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    # Deleting a parent removes only its own reference rows.
    parent_data_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_data_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Deleting a referenced child is blocked at the database level.
    child_data_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_data_types.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Field on the parent that carries the reference.
    field_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_list: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    parent_data_type: Mapped["AgentDataType"] = relationship(
        "AgentDataType",
        back_populates="child_references",
        foreign_keys=[parent_data_type_id],
    )
    child_data_type: Mapped["AgentDataType"] = relationship(
        "AgentDataType",
        back_populates="referenced_by",
        foreign_keys=[child_data_type_id],
    )

    def __repr__(self) -> str:
        return (
            f"<AgentDataTypeChildReference parent={self.parent_data_type_id} "
            f"field={self.field_name} child={self.child_data_type_id}>"
        )
