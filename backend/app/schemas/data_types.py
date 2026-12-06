"""Pydantic v2 schemas for Agent Data Type CRUD operations.

A data type carries one **canonical definition** (JSON Schema, exposed in the
API as ``schema``) plus a derived **guided projection** (``fields``). Clients may
submit either view:

* guided fields (``fields``) — the original payload shape, still fully supported
  and the shape existing clients and tests send;
* a source definition (``schema``) — the canonical JSON Schema; when both are
  supplied the canonical definition wins and the projection is regenerated.

The ``canonical_schema`` Python attribute is aliased to ``schema`` on the wire
because Pydantic v2 reserves the ``schema`` attribute name on ``BaseModel``.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.data_types import schema_canonicalizer as canonical


class DataTypeFieldType(str, Enum):
    """Supported field types for data type definitions."""

    string = "string"
    number = "number"
    boolean = "boolean"
    date = "date"
    datetime = "datetime"
    enum = "enum"
    child = "child"


class EnumValueDef(BaseModel):
    """One allowed enum value with an optional human-readable description.

    Backward compatible: a bare ``str`` in ``enum_values`` is still valid and
    is treated as ``description=None``. The values live in the AgentDataType
    ``fields`` JSON column — no DB migration is required for this extension.
    """

    value: str
    description: str | None = None

    @field_validator("value")
    @classmethod
    def value_must_not_be_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Enum value must not be empty")
        return v.strip()


def enum_plain_values(enum_values: list[Any] | None) -> list[str]:
    """Extract the plain allowed values from an enum_values list.

    Accepts the legacy plain-string shape and the extended
    ``{value, description}`` object shape interchangeably.
    """
    if not enum_values:
        return []
    values: list[str] = []
    for entry in enum_values:
        if isinstance(entry, str):
            values.append(entry)
        elif isinstance(entry, dict) and entry.get("value") is not None:
            values.append(str(entry["value"]))
        elif isinstance(entry, EnumValueDef):
            values.append(entry.value)
    return values


def enum_descriptions(enum_values: list[Any] | None) -> dict[str, str | None]:
    """Map allowed value → description (None when absent / legacy string)."""
    if not enum_values:
        return {}
    result: dict[str, str | None] = {}
    for entry in enum_values:
        if isinstance(entry, str):
            result[entry] = None
        elif isinstance(entry, dict) and entry.get("value") is not None:
            result[str(entry["value"])] = entry.get("description")
        elif isinstance(entry, EnumValueDef):
            result[entry.value] = entry.description
    return result


def parse_schema_payload(raw: Any) -> dict[str, Any] | None:
    """Accept a JSON object or a JSON string and return a dict.

    Raises ``ValueError`` with a readable message when the input cannot be
    parsed as a JSON object — used by the request validators so the API returns
    a field-specific 422 instead of a generic serialisation error.
    """
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"Schema source is not valid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("Schema source must be a JSON object")
        return parsed
    raise ValueError("Schema source must be a JSON object or a JSON string")


def _raise_definition_problems(problems: list[canonical.SchemaProblem]) -> None:
    if problems:
        details = "; ".join(
            f"{p.field}: {p.message}" if p.field else p.message for p in problems
        )
        raise ValueError(f"Invalid data type definition — {details}")


class DataTypeFieldCreate(BaseModel):
    """A single typed field definition within a data type schema."""

    name: str
    description: str = ""
    type: DataTypeFieldType
    enum_values: list[str | EnumValueDef] | None = None
    required: bool = True
    default: Any = None
    # List marker: a list of the field's type (primitive or child records).
    is_list: bool = False
    # Child data type reference (``type == "child"`` only). The child's data
    # type **id** is stored, so a child rename never rewrites the parent.
    child_data_type_id: uuid.UUID | None = None
    child_data_type_slug: str | None = None

    @field_validator("name")
    @classmethod
    def name_must_not_be_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Field name must not be empty")
        return v.strip()

    @field_validator("enum_values")
    @classmethod
    def validate_enum_value_entries(
        cls, v: list[str | EnumValueDef] | None
    ) -> list[str | EnumValueDef] | None:
        """Reject empty/duplicate enum values (legacy strings + described
        object entries share one namespace)."""
        if v is None:
            return None
        seen: set[str] = set()
        for entry in v:
            value = entry if isinstance(entry, str) else entry.value
            if not value or not value.strip():
                raise ValueError("Enum values must not be empty")
            if value in seen:
                raise ValueError(f"Duplicate enum value '{value}'")
            seen.add(value)
        return v

    @model_validator(mode="after")
    def validate_field_shape(self) -> "DataTypeFieldCreate":
        if self.type == DataTypeFieldType.enum and not self.enum_values:
            raise ValueError(
                f"enum_values is required when field '{self.name}' has type 'enum'"
            )
        if self.type == DataTypeFieldType.child and self.child_data_type_id is None:
            raise ValueError(
                f"child_data_type_id is required when field '{self.name}' has type 'child'"
            )
        if (
            self.type != DataTypeFieldType.child
            and self.child_data_type_id is not None
        ):
            raise ValueError(
                f"child_data_type_id is only valid when field '{self.name}' has type 'child'"
            )
        return self


class DataTypeFieldResponse(BaseModel):
    """A single typed field definition in API responses."""

    model_config = {"from_attributes": True}

    name: str
    description: str = ""
    type: DataTypeFieldType
    enum_values: list[str | EnumValueDef] | None = None
    required: bool = True
    default: Any = None
    is_list: bool = False
    child_data_type_id: uuid.UUID | None = None
    child_data_type_slug: str | None = None


class DataTypeChildReferenceResponse(BaseModel):
    """One child-reference row where this data type is the parent."""

    model_config = {"from_attributes": True}

    id: uuid.UUID | None = None
    field_name: str
    is_list: bool = False
    child_data_type_id: uuid.UUID
    child_data_type_name: str | None = None
    child_data_type_slug: str | None = None


class DataTypeParentFieldReference(BaseModel):
    """Where a parent data type references the data type being viewed."""

    field_name: str
    is_list: bool = False


class DataTypeParentReference(BaseModel):
    """A data type that references the viewed data type as a child."""

    id: str
    name: str
    fields: list[DataTypeParentFieldReference] = []


class DataTypeConsumer(BaseModel):
    """A registry consumer (agent type or decision tool) by id and name."""

    id: str
    name: str


class DataTypeUsageInfo(BaseModel):
    """Expanded usage information for a data type (``?usage=true``)."""

    # Backward-compatible alias of ``output_agent_types`` (pre-change shape).
    referencing_agent_types: list[DataTypeConsumer] = []
    output_agent_types: list[DataTypeConsumer] = []
    input_agent_types: list[DataTypeConsumer] = []
    parent_data_types: list[DataTypeParentReference] = []
    decision_tools: list[DataTypeConsumer] = []
    child_references: list[DataTypeChildReferenceResponse] = []
    total_dependents: int = 0


class _DefinitionPayloadMixin(BaseModel):
    """Shared schema-source parsing for create/update/validate payloads."""

    model_config = ConfigDict(populate_by_name=True)

    canonical_schema: dict[str, Any] | str | None = Field(
        default=None,
        alias="schema",
        description=(
            "Canonical JSON Schema definition (the source view). When supplied "
            "it is authoritative and the guided projection is regenerated."
        ),
    )

    @field_validator("canonical_schema", mode="before")
    @classmethod
    def _parse_source(cls, v: Any) -> dict[str, Any] | None:
        return parse_schema_payload(v)


class DataTypeCreate(_DefinitionPayloadMixin):
    """Request body for creating a new data type.

    Supply guided ``fields``, a canonical ``schema``, or both. When both are
    supplied the canonical definition wins and ``fields`` is regenerated.
    """

    name: str
    slug: str
    description: str | None = None
    fields: list[DataTypeFieldCreate] | None = None

    @model_validator(mode="after")
    def validate_definition(self) -> "DataTypeCreate":
        if self.canonical_schema is None and self.fields is None:
            raise ValueError(
                "Provide either 'fields' or 'schema' (a canonical definition)"
            )
        if self.canonical_schema is not None:
            _raise_definition_problems(canonical.validate_schema(self.canonical_schema))
        if self.fields is not None:
            _validate_guided_fields_for_write(self.fields)
        return self


class DataTypeUpdate(_DefinitionPayloadMixin):
    """Request body for updating an existing data type. All fields optional."""

    name: str | None = None
    slug: str | None = None
    description: str | None = None
    fields: list[DataTypeFieldCreate] | None = None

    @model_validator(mode="after")
    def validate_definition_if_present(self) -> "DataTypeUpdate":
        if self.canonical_schema is not None:
            _raise_definition_problems(canonical.validate_schema(self.canonical_schema))
        if self.fields is not None:
            _validate_guided_fields_for_write(self.fields)
        return self


def _validate_guided_fields_for_write(fields: list[DataTypeFieldCreate]) -> None:
    """Mirror the canonicalizer's guided-field validation at the API boundary."""
    if not fields:
        raise ValueError("At least one field is required")
    field_names = [f.name for f in fields]
    if len(field_names) != len(set(field_names)):
        seen: set[str] = set()
        duplicates = {n for n in field_names if n in seen or seen.add(n)}
        raise ValueError(
            f"Duplicate field names not allowed: {', '.join(sorted(duplicates))}"
        )


class DataTypeProblem(BaseModel):
    """One field-level problem returned by the validate-source route."""

    field: str | None = None
    message: str


class DataTypeValidateSourceRequest(_DefinitionPayloadMixin):
    """Validate a source-mode definition without persisting it."""

    fields: list[DataTypeFieldCreate] | None = None


class DataTypeValidateSourceResponse(BaseModel):
    """Validation result for a source-mode definition."""

    model_config = ConfigDict(populate_by_name=True)

    valid: bool
    is_guided_representable: bool = False
    canonical_schema: dict[str, Any] | None = Field(default=None, alias="schema")
    fields: list[DataTypeFieldResponse] = []
    problems: list[DataTypeProblem] = []


class DataTypeResponse(BaseModel):
    """Response body for a single data type."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    fields: list[DataTypeFieldResponse]
    canonical_schema: dict[str, Any] | None = Field(default=None, alias="schema")
    schema_version: int = 1
    is_guided_representable: bool = True
    child_references: list[DataTypeChildReferenceResponse] = []
    child_reference_count: int = 0
    dependent_parents: list[DataTypeParentReference] = []
    usage: DataTypeUsageInfo | None = None
    created_at: datetime
    updated_at: datetime


class DataTypeListResponse(BaseModel):
    """Paginated list response for data types."""

    items: list[DataTypeResponse]
    total: int
    page: int
    page_size: int
