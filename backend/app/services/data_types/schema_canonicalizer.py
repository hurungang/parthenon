"""Canonical definition ↔ guided field projection.

The registry data type stores one canonical definition (``AgentDataType.schema``,
a JSON Schema document) and one *guided projection* (``AgentDataType.fields``)
that is regenerated from it. This module is the pure conversion layer between the
two; it performs no database access and has no I/O.

Supported subset
----------------
A canonical definition is an ordered top-level object of properties:

* ``string``  → ``{"type": "string"}``
* ``number``  → ``{"type": "number"}``
* ``boolean`` → ``{"type": "boolean"}``
* ``date``    → ``{"type": "string", "format": "date"}``
* ``enum``    → ``{"type": "string", "enum": [...]}`` (optionally carrying
  ``x-parthenon-enum-values`` so per-value descriptions survive the round trip)
* ``text``    → ``{"type": "string", "x-parthenon-multiline": true}``
  (a multi-line string; validated exactly like ``string``)
* one-level child reference → ``{"type": "object",
  "x-parthenon-data-type-id": "<uuid>", "x-parthenon-data-type-slug": "<slug>"}``
  (the slug extension is optional and readability-only)
* a list of any of the above → ``{"type": "array", "items": <the above>}``

Every property may carry ``description``, ``default`` and may be listed in the
top-level ``required`` array.

The child reference is keyed by the child's **data type id**, so renaming the
child never rewrites the parent. Deeper nesting (a child that itself has
children), inline nested objects, arrays of arrays, ``$ref``/composition
keywords and unsupported primitive types are rejected as not representable by
the product — never silently truncated.

Validation keywords the product never enforces (``pattern``, ``minimum``,
``maximum``, …) are STRIPPED by :func:`strip_unsupported_keywords` instead of
flagging the definition non-representable, so every stored definition stays
editable in both the guided form and the schema source.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field as dataclass_field
from typing import Any

#: Extension carrying the child data type's UUID on a child-bearing property.
CHILD_ID_KEY = "x-parthenon-data-type-id"
#: Optional readability-only extension carrying the child data type's slug.
CHILD_SLUG_KEY = "x-parthenon-data-type-slug"
#: Extension preserving per-enum-value descriptions (standard ``enum`` stays
#: a plain list of strings so the document is still valid JSON Schema).
ENUM_VALUES_KEY = "x-parthenon-enum-values"
#: Extension marking a string field as multi-line (the ``text`` guided type).
MULTILINE_KEY = "x-parthenon-multiline"

#: ``schema_version`` dialects. Version 1 marks definitions backfilled from the
#: legacy ``fields`` column; authored/saved definitions are version 2.
SCHEMA_VERSION_BACKFILLED = 1
SCHEMA_VERSION_AUTHORED = 2

SUPPORTED_PRIMITIVE_TYPES = frozenset(
    {"string", "number", "boolean", "enum", "date", "datetime", "text"}
)
GUIDED_FIELD_TYPES = SUPPORTED_PRIMITIVE_TYPES | {"child"}

#: Validation keywords the product never enforces. They are STRIPPED (not
#: flagged non-representable) so every stored definition stays editable in
#: both the guided form and the schema source.
_STRIPPABLE_KEYWORDS = frozenset(
    {
        "pattern",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
    }
)

#: Keywords retained on a property when stripping unsupported ones.
_SUPPORTED_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "items",
        "enum",
        "description",
        "default",
        "format",
        CHILD_ID_KEY,
        CHILD_SLUG_KEY,
        ENUM_VALUES_KEY,
        MULTILINE_KEY,
    }
)

#: JSON Schema keywords that compose or nest a definition beyond the product's
#: one-level subset. Their presence is a hard rejection on save.
_UNSUPPORTED_SCHEMA_KEYWORDS = frozenset(
    {
        "$ref",
        "$defs",
        "definitions",
        "oneOf",
        "anyOf",
        "allOf",
        "not",
        "if",
        "then",
        "else",
        "patternProperties",
        "dependentSchemas",
        "propertyNames",
        "unevaluatedProperties",
        "prefixItems",
        "contains",
    }
)


class SchemaDefinitionError(ValueError):
    """Raised when a definition cannot be represented by the product.

    Carries field-level problems so API callers can point at the offending
    field rather than returning a generic validation failure.
    """

    def __init__(self, problems: list["SchemaProblem"]) -> None:
        self.problems = list(problems)
        message = "; ".join(
            f"{p.field}: {p.message}" if p.field else p.message for p in self.problems
        )
        super().__init__(message or "Invalid data type definition")


@dataclass(frozen=True)
class SchemaProblem:
    """One field-level problem with a definition."""

    field: str | None
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {"field": self.field, "message": self.message}


@dataclass(frozen=True)
class ChildReferenceSpec:
    """One child-reference row derived from a canonical definition."""

    field_name: str
    child_data_type_id: uuid.UUID
    is_list: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "field_name": self.field_name,
            "child_data_type_id": str(self.child_data_type_id),
            "is_list": self.is_list,
        }


@dataclass
class ProjectionResult:
    """Outcome of projecting one view of a definition into the other."""

    schema: dict[str, Any]
    fields: list[dict[str, Any]]
    representable: bool
    problems: list[SchemaProblem] = dataclass_field(default_factory=list)


@dataclass
class FieldDifference:
    """One field-level difference between a definition and its projection."""

    field: str
    kind: str
    definition_value: Any = None
    projection_value: Any = None


@dataclass
class ProjectionDrift:
    """Drift report for one data type."""

    has_definition: bool
    representable: bool
    drifted: bool
    expected_fields: list[dict[str, Any]]
    differences: list[FieldDifference] = dataclass_field(default_factory=list)


# ── small helpers ────────────────────────────────────────────────────────────


def _enum_entries(enum_values: Any) -> list[dict[str, Any]]:
    """Normalise either legacy shape into ``[{value, description}]``."""
    if not isinstance(enum_values, list):
        return []
    entries: list[dict[str, Any]] = []
    for entry in enum_values:
        if isinstance(entry, str):
            entries.append({"value": entry, "description": None})
        elif isinstance(entry, dict) and entry.get("value") is not None:
            entries.append(
                {
                    "value": str(entry["value"]),
                    "description": entry.get("description"),
                }
            )
        elif hasattr(entry, "value"):  # EnumValueDef / pydantic model
            entries.append(
                {
                    "value": str(entry.value),
                    "description": getattr(entry, "description", None),
                }
            )
    return entries


def _enum_plain_values(enum_values: Any) -> list[str]:
    return [entry["value"] for entry in _enum_entries(enum_values)]


def _type_value(value: Any) -> str:
    """Return the plain string of a field type (tolerates str-Enum members)."""
    raw = getattr(value, "value", value)
    return str(raw) if raw is not None else ""


def _parse_uuid(raw: Any) -> uuid.UUID | None:
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


def _child_id(value: dict[str, Any]) -> uuid.UUID | None:
    return _parse_uuid(value.get(CHILD_ID_KEY))


def _primitive_property(field_type: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Build the JSON Schema fragment for one primitive field."""
    if field_type == "enum":
        plain = _enum_plain_values(entry.get("enum_values"))
        prop: dict[str, Any] = {"type": "string", "enum": plain}
        described = [e for e in _enum_entries(entry.get("enum_values")) if e.get("description")]
        if described:
            prop[ENUM_VALUES_KEY] = _enum_entries(entry.get("enum_values"))
        return prop
    if field_type == "date":
        return {"type": "string", "format": "date"}
    if field_type == "datetime":
        return {"type": "string", "format": "date-time"}
    if field_type == "text":
        return {"type": "string", MULTILINE_KEY: True}
    if field_type in ("string", "number", "boolean"):
        return {"type": field_type}
    return {}


def _child_property(entry: dict[str, Any]) -> dict[str, Any]:
    raw_id = entry.get("child_data_type_id")
    prop: dict[str, Any] = {
        "type": "object",
        CHILD_ID_KEY: str(raw_id) if raw_id is not None else "",
    }
    slug = entry.get("child_data_type_slug")
    if isinstance(slug, str) and slug:
        prop[CHILD_SLUG_KEY] = slug
    return prop


def _copy_common_keywords(prop: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    description = entry.get("description")
    if isinstance(description, str) and description:
        prop["description"] = description
    if "default" in entry and entry.get("default") is not None:
        prop["default"] = entry["default"]
    return prop


def _field_from_pointer(
    name: str,
    prop: dict[str, Any],
    required: bool,
    is_list: bool = False,
    item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert one canonical property (or array item) into a guided field dict."""
    source = item if item is not None else prop
    description = prop.get("description", source.get("description", ""))
    if not isinstance(description, str):
        description = ""
    field: dict[str, Any] = {
        "name": name,
        "description": description,
        "type": "string",
        "required": required,
        "is_list": is_list,
    }
    if "default" in prop and prop.get("default") is not None:
        field["default"] = prop["default"]

    child = _child_id(source)
    if child is not None:
        field["type"] = "child"
        field["child_data_type_id"] = str(child)
        slug = source.get(CHILD_SLUG_KEY)
        if isinstance(slug, str) and slug:
            field["child_data_type_slug"] = slug
        return field

    json_type = source.get("type")
    if json_type == "string":
        if source.get("format") == "date":
            field["type"] = "date"
        elif source.get("format") == "date-time":
            field["type"] = "datetime"
        elif isinstance(source.get("enum"), list):
            field["type"] = "enum"
            described = source.get(ENUM_VALUES_KEY)
            if isinstance(described, list):
                field["enum_values"] = [
                    {
                        "value": str(e.get("value")),
                        "description": e.get("description"),
                    }
                    for e in described
                    if isinstance(e, dict) and e.get("value") is not None
                ]
            else:
                field["enum_values"] = [str(v) for v in source.get("enum", [])]
        elif source.get(MULTILINE_KEY) is True:
            field["type"] = "text"
        else:
            field["type"] = "string"
    elif json_type == "number":
        field["type"] = "number"
    elif json_type == "boolean":
        field["type"] = "boolean"
    return field


def _field_signature(field: dict[str, Any]) -> dict[str, Any]:
    """Normalise a field dict so stored/projected copies compare reliably."""
    enum_entries = _enum_entries(field.get("enum_values"))
    return {
        "name": str(field.get("name", "")),
        "description": field.get("description") or "",
        "type": _type_value(field.get("type", "string")),
        "required": bool(field.get("required", True)),
        "default": field.get("default"),
        "is_list": bool(field.get("is_list", False)),
        "child_data_type_id": (
            str(field["child_data_type_id"])
            if field.get("child_data_type_id") is not None
            else None
        ),
        "child_data_type_slug": field.get("child_data_type_slug") or None,
        "enum_values": [
            {"value": e["value"], "description": e.get("description")}
            for e in enum_entries
        ],
    }


def normalize_field(field: dict[str, Any]) -> dict[str, Any]:
    """Return the canonical stored shape of one guided field definition."""
    signature = _field_signature(field)
    normalized: dict[str, Any] = {
        "name": signature["name"],
        "description": signature["description"],
        "type": signature["type"],
        "required": signature["required"],
        "is_list": signature["is_list"],
    }
    if signature["default"] is not None:
        normalized["default"] = signature["default"]
    if signature["enum_values"]:
        normalized["enum_values"] = signature["enum_values"]
    if signature["child_data_type_id"] is not None:
        normalized["child_data_type_id"] = signature["child_data_type_id"]
    if signature["child_data_type_slug"] is not None:
        normalized["child_data_type_slug"] = signature["child_data_type_slug"]
    return normalized


def _schemas_equivalent(left: Any, right: Any) -> bool:
    """Compare two canonical definitions, ignoring ``required`` ordering."""

    def normalize(node: Any) -> Any:
        if isinstance(node, dict):
            result = {key: normalize(value) for key, value in node.items()}
            if "required" in result and isinstance(result["required"], list):
                result["required"] = sorted(str(v) for v in result["required"])
            elif "properties" in result:
                # An omitted ``required`` and an empty one are the same thing.
                result["required"] = []
            return result
        if isinstance(node, list):
            return [normalize(item) for item in node]
        return node

    return normalize(left) == normalize(right)


# ── guided fields → canonical definition ─────────────────────────────────────


def _validate_guided_fields(fields: Any) -> list[SchemaProblem]:
    """Validate the guided field list, returning field-level problems."""
    problems: list[SchemaProblem] = []
    if not isinstance(fields, list) or not fields:
        problems.append(SchemaProblem(None, "At least one field is required"))
        return problems

    seen: set[str] = set()
    for index, entry in enumerate(fields):
        if not isinstance(entry, dict):
            problems.append(SchemaProblem(None, f"Field #{index + 1} must be an object"))
            continue

        name = entry.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            problems.append(SchemaProblem(None, f"Field #{index + 1} has an empty name"))
            continue
        if name in seen:
            problems.append(SchemaProblem(name, f"Duplicate field name '{name}'"))
        seen.add(name)

        field_type = entry.get("type")
        if field_type not in GUIDED_FIELD_TYPES:
            problems.append(
                SchemaProblem(name, f"Unsupported field type '{field_type}'")
            )
            continue

        if field_type == "enum":
            values = _enum_plain_values(entry.get("enum_values"))
            if not values:
                problems.append(
                    SchemaProblem(name, "enum_values is required when field type is 'enum'")
                )
            elif len(values) != len(set(values)):
                problems.append(SchemaProblem(name, "Enum values must be unique"))

        if field_type == "child":
            raw_child = entry.get("child_data_type_id")
            child_id = _parse_uuid(raw_child)
            if raw_child in (None, ""):
                problems.append(
                    SchemaProblem(name, "child_data_type_id is required for a child field")
                )
            elif child_id is None:
                problems.append(
                    SchemaProblem(name, f"child_data_type_id '{raw_child}' is not a valid UUID")
                )
        elif entry.get("child_data_type_id") is not None:
            problems.append(
                SchemaProblem(
                    name, "child_data_type_id is only valid for 'child' fields"
                )
            )

    return problems


def fields_to_schema(fields: Any, *, strict: bool = True) -> dict[str, Any]:
    """Project the guided field list into the canonical definition.

    ``strict=True`` (the write path) rejects invalid field lists with
    :class:`SchemaDefinitionError`. ``strict=False`` (the read path for legacy
    rows) is total: unrepresentable entries are kept by name so nothing is
    silently truncated, and the caller learns representability separately via
    :func:`project_fields`.
    """
    if strict:
        problems = _validate_guided_fields(fields)
        if problems:
            raise SchemaDefinitionError(problems)

    schema: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
    if not isinstance(fields, list):
        return schema

    properties: dict[str, Any] = {}
    required: list[str] = []

    for entry in fields:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            continue

        field_type = entry.get("type")
        is_list = bool(entry.get("is_list", False))

        if field_type == "child":
            item = _child_property(entry)
        elif field_type == "enum" and not _enum_plain_values(entry.get("enum_values")):
            item = {"type": "string"}
        else:
            item = _primitive_property(_type_value(field_type), entry)

        if is_list:
            prop: dict[str, Any] = {"type": "array", "items": item}
        else:
            prop = item
        _copy_common_keywords(prop, entry)

        properties[name] = prop
        if entry.get("required") is True:
            required.append(name)

    schema["properties"] = properties
    schema["required"] = required
    return schema


def project_fields(fields: Any) -> ProjectionResult:
    """Derive a canonical definition from legacy/guided fields (never raises)."""
    schema = fields_to_schema(fields, strict=False)
    representable = is_guided_representable(schema)
    # The projection is the canonical stored shape of the same fields.
    normalized: list[dict[str, Any]] = []
    if isinstance(fields, list):
        for entry in fields:
            if isinstance(entry, dict):
                normalized.append(normalize_field(entry))
    return ProjectionResult(
        schema=schema,
        fields=normalized,
        representable=representable,
        problems=_validate_guided_fields(fields),
    )


# ── canonical definition → guided fields ─────────────────────────────────────


def _property_problems(name: str, prop: Any) -> list[SchemaProblem]:
    """Validate one canonical property against the supported subset."""
    problems: list[SchemaProblem] = []
    if not isinstance(prop, dict):
        return [SchemaProblem(name, "Property definition must be an object")]

    unsupported = _UNSUPPORTED_SCHEMA_KEYWORDS.intersection(prop)
    if unsupported:
        problems.append(
            SchemaProblem(
                name,
                "Unsupported schema keyword(s): " + ", ".join(sorted(unsupported)),
            )
        )

    json_type = prop.get("type")
    if json_type == "array":
        items = prop.get("items")
        if not isinstance(items, dict):
            problems.append(SchemaProblem(name, "Array fields require an 'items' definition"))
            return problems
        if items.get("type") == "array":
            problems.append(SchemaProblem(name, "Nested arrays are not supported"))
            return problems
        if items.get("type") == "object":
            if items.get(CHILD_ID_KEY) is None:
                problems.append(
                    SchemaProblem(
                        name,
                        "Nested objects are not supported — use a child data type reference",
                    )
                )
            elif _child_id(items) is None:
                problems.append(
                    SchemaProblem(
                        name,
                        f"child data type id '{items.get(CHILD_ID_KEY)}' is not a valid UUID",
                    )
                )
            elif "properties" in items:
                # A child reference must not carry nested properties of its own.
                problems.append(
                    SchemaProblem(
                        name,
                        "Child references must not inline nested properties (one level only)",
                    )
                )
            return problems
        problems.extend(_primitive_problems(name, items))
        return problems

    if json_type == "object":
        if prop.get(CHILD_ID_KEY) is None:
            problems.append(
                SchemaProblem(
                    name,
                    "Nested objects are not supported — use a child data type reference",
                )
            )
        elif _child_id(prop) is None:
            problems.append(
                SchemaProblem(
                    name,
                    f"child data type id '{prop.get(CHILD_ID_KEY)}' is not a valid UUID",
                )
            )
        elif "properties" in prop:
            problems.append(
                SchemaProblem(
                    name,
                    "Child references must not inline nested properties (one level only)",
                )
            )
        return problems

    problems.extend(_primitive_problems(name, prop))
    return problems


def _primitive_problems(name: str, prop: dict[str, Any]) -> list[SchemaProblem]:
    problems: list[SchemaProblem] = []
    json_type = prop.get("type")
    if json_type not in ("string", "number", "boolean"):
        problems.append(
            SchemaProblem(name, f"Unsupported property type '{json_type}'")
        )
        return problems
    if json_type == "string" and "enum" in prop:
        values = prop.get("enum")
        if not isinstance(values, list) or not values:
            problems.append(
                SchemaProblem(name, "'enum' must be a non-empty list of values")
            )
        elif not all(isinstance(v, str) and v.strip() for v in values):
            problems.append(SchemaProblem(name, "Enum values must be non-empty strings"))
        elif len(values) != len(set(values)):
            problems.append(SchemaProblem(name, "Enum values must be unique"))
    # Additional standard keywords (``pattern``, ``minimum``, an unknown
    # ``format``, …) are preserved in the definition but make it non-guided-
    # representable; :func:`is_guided_representable` reports that. They are not
    # a hard error.
    return problems


def strip_unsupported_keywords(node: Any) -> Any:
    """Recursively strip validation keywords the product never enforces.

    ``pattern``/``minimum``/``maximum`` and every other keyword outside the
    supported set are removed (also from nested ``items``), and ``integer``
    types map to ``number``. The result is fully editable in both the guided
    form and the schema source. Structural keywords the product rejects
    (composition/nesting) are NOT handled here — :func:`validate_schema`
    still rejects those.
    """
    if isinstance(node, list):
        return [strip_unsupported_keywords(item) for item in node]
    if not isinstance(node, dict):
        return node
    stripped: dict[str, Any] = {}
    for key, value in node.items():
        key_str = str(key)
        if key_str in _STRIPPABLE_KEYWORDS:
            continue
        if key_str == "type" and value == "integer":
            stripped[key_str] = "number"
            continue
        if key_str in ("enum", "default", "x-parthenon-enum-values"):
            # Leaf values — enum entries and defaults are business data, not
            # schema keywords; never recurse into them.
            stripped[key_str] = value
            continue
        if key_str == "properties" and isinstance(value, dict):
            # Property NAMES are field names, not keywords — keep every key,
            # stripping each property definition.
            stripped[key_str] = {
                name: strip_unsupported_keywords(prop) for name, prop in value.items()
            }
            continue
        if key_str in _SUPPORTED_KEYWORDS or key_str.startswith("x-parthenon-"):
            stripped[key_str] = strip_unsupported_keywords(value)
            continue
        # Any other unknown keyword is not part of the supported model —
        # strip it rather than flagging the definition non-representable.
    return stripped


def validate_schema(schema: Any) -> list[SchemaProblem]:
    """Validate a canonical definition against the product's supported subset.

    Returns an empty list when the definition is valid. Structural problems
    (deeper nesting, unsupported types, composition keywords, malformed enums,
    child references without an id) are hard rejections. Additional standard
    keywords are allowed — the definition stays saveable and read-only in the
    guided view (:func:`is_guided_representable` reports that).
    """
    problems: list[SchemaProblem] = []
    if not isinstance(schema, dict):
        return [SchemaProblem(None, "Definition must be a JSON object")]

    top_unsupported = _UNSUPPORTED_SCHEMA_KEYWORDS.intersection(schema)
    if top_unsupported:
        problems.append(
            SchemaProblem(
                None,
                "Unsupported schema keyword(s): " + ", ".join(sorted(top_unsupported)),
            )
        )

    if schema.get("type") != "object":
        problems.append(SchemaProblem(None, "Top-level definition must have type 'object'"))

    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        problems.append(SchemaProblem(None, "At least one field is required"))
        return problems

    required = schema.get("required", [])
    if required is None:
        required = []
    if not isinstance(required, list):
        problems.append(SchemaProblem(None, "'required' must be a list of field names"))
        required = []
    unknown_required = [name for name in required if name not in properties]
    for name in unknown_required:
        problems.append(
            SchemaProblem(str(name), "'required' refers to a field that is not defined")
        )

    for name, prop in properties.items():
        field_name = str(name)
        if not field_name.strip():
            problems.append(SchemaProblem(None, "Field names must not be empty"))
            continue
        problems.extend(_property_problems(field_name, prop))

    return problems


def is_guided_representable(schema: Any) -> bool:
    """Report whether the guided editor can fully display this definition.

    Unsupported validation keywords (``pattern`` etc.) are stripped first, so
    they never make a definition non-representable — only genuinely
    unsupported constructs (nested objects, non-string enums, composition
    keywords) do.
    """
    schema = strip_unsupported_keywords(schema)
    if validate_schema(schema):
        return False
    fields = schema_to_fields(schema)
    rebuilt = fields_to_schema(fields, strict=False)
    return _schemas_equivalent(schema, rebuilt)


def schema_to_fields(schema: Any) -> list[dict[str, Any]]:
    """Project the canonical definition into the guided field list.

    Best effort: a definition that exceeds the guided subset still yields a
    field entry per property (never truncated), and
    :func:`is_guided_representable` reports the limitation.
    """
    if not isinstance(schema, dict):
        return []
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []
    required = schema.get("required")
    required_names = set(required) if isinstance(required, list) else set()

    fields: list[dict[str, Any]] = []
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            fields.append(
                {
                    "name": str(name),
                    "description": "",
                    "type": "string",
                    "required": name in required_names,
                    "is_list": False,
                }
            )
            continue
        required_flag = name in required_names
        if prop.get("type") == "array":
            item = prop.get("items")
            field = _field_from_pointer(
                str(name),
                prop,
                required_flag,
                is_list=True,
                item=item if isinstance(item, dict) else None,
            )
        else:
            field = _field_from_pointer(str(name), prop, required_flag)
        fields.append(field)
    return fields


def project_schema(schema: Any) -> ProjectionResult:
    """Derive the guided projection and representability from a definition.

    Unsupported validation keywords are stripped from the returned
    definition (the source-only state becomes unreachable for stored rows).
    """
    schema = strip_unsupported_keywords(schema)
    problems = validate_schema(schema)
    fields = schema_to_fields(schema)
    return ProjectionResult(
        schema=schema if isinstance(schema, dict) else {},
        fields=fields,
        representable=not problems and is_guided_representable(schema),
        problems=problems,
    )


def regenerate_projection(schema: Any) -> list[dict[str, Any]]:
    """Regenerate the guided projection from the canonical definition."""
    return schema_to_fields(schema)


# ── child references ─────────────────────────────────────────────────────────


def extract_child_references(schema: Any) -> list[ChildReferenceSpec]:
    """Derive the child-reference rows a canonical definition describes."""
    if not isinstance(schema, dict):
        return []
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []

    specs: list[ChildReferenceSpec] = []
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            continue
        is_list = False
        source = prop
        if prop.get("type") == "array":
            is_list = True
            source = prop.get("items") if isinstance(prop.get("items"), dict) else {}
        child_id = _child_id(source)
        if child_id is None:
            continue
        specs.append(
            ChildReferenceSpec(
                field_name=str(name),
                child_data_type_id=child_id,
                is_list=is_list,
            )
        )
    return specs


# ── drift detection ──────────────────────────────────────────────────────────


def detect_projection_drift(schema: Any, fields: Any) -> ProjectionDrift:
    """Compare a canonical definition with its stored guided projection.

    The definition is authoritative: drift is reported when the stored
    projection disagrees with what the definition projects to. Rows with no
    canonical definition are reported as ``has_definition=False`` (pre-change
    rows, not yet saved).
    """
    if not isinstance(schema, dict) or not schema:
        return ProjectionDrift(
            has_definition=False,
            representable=False,
            drifted=False,
            expected_fields=[],
            differences=[],
        )

    expected = schema_to_fields(schema)
    stored = fields if isinstance(fields, list) else []
    expected_by_name = {f["name"]: _field_signature(f) for f in expected}
    stored_by_name = {
        str(f.get("name", "")): _field_signature(f)
        for f in stored
        if isinstance(f, dict)
    }

    differences: list[FieldDifference] = []

    for index, field in enumerate(expected):
        name = field["name"]
        if name not in stored_by_name:
            differences.append(
                FieldDifference(name, "missing_in_projection", field)
            )
            continue
        expected_sig = expected_by_name[name]
        stored_sig = stored_by_name[name]
        for attribute in (
            "description",
            "type",
            "required",
            "default",
            "is_list",
            "child_data_type_id",
            "child_data_type_slug",
            "enum_values",
        ):
            if expected_sig[attribute] != stored_sig[attribute]:
                differences.append(
                    FieldDifference(
                        name,
                        attribute,
                        expected_sig[attribute],
                        stored_sig[attribute],
                    )
                )
        # Positional drift is only meaningful when every expected field exists.
        if index < len(stored) and isinstance(stored[index], dict):
            if str(stored[index].get("name", "")) != name:
                differences.append(
                    FieldDifference(name, "order", name, stored[index].get("name"))
                )

    for field in stored:
        if isinstance(field, dict) and str(field.get("name", "")) not in expected_by_name:
            differences.append(
                FieldDifference(
                    str(field.get("name", "")), "unexpected_in_projection", None, field
                )
            )

    return ProjectionDrift(
        has_definition=True,
        representable=is_guided_representable(schema),
        drifted=bool(differences),
        expected_fields=expected,
        differences=differences,
    )


# ── read helper for legacy rows ──────────────────────────────────────────────


def resolve_definition(
    schema: Any, fields: Any
) -> tuple[dict[str, Any], bool]:
    """Resolve the definition a data type should be read as.

    When a canonical definition exists it wins. Pre-change rows (no
    definition) are read as if their definition were derived from ``fields``.
    Returns ``(schema, is_guided_representable)``.
    """
    if isinstance(schema, dict) and schema:
        stripped = strip_unsupported_keywords(schema)
        return stripped, is_guided_representable(stripped)
    projection = project_fields(fields)
    return projection.schema, projection.representable
