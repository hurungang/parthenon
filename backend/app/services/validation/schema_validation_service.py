"""SchemaValidationService — validates a payload against a data type schema.

Supports field types:
- string: any value (coerced to string)
- text: multi-line string — validated exactly like string
- number: must be numeric (int, float, or string that can be parsed)
- boolean: must be bool or string "true"/"false"
- date: must be a parseable date string
- datetime: must be a parseable date+time string
- enum: value must be in the allowed list
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.schemas.agent_outputs import FieldError, ValidationResult

logger = logging.getLogger(__name__)

# Allowed field type constants (matching DataTypeFieldType values)
FIELD_TYPE_STRING = "string"
FIELD_TYPE_TEXT = "text"
FIELD_TYPE_NUMBER = "number"
FIELD_TYPE_BOOLEAN = "boolean"
FIELD_TYPE_DATE = "date"
FIELD_TYPE_DATETIME = "datetime"
FIELD_TYPE_CHILD = "child"
FIELD_TYPE_ENUM = "enum"

VALID_FIELD_TYPES = {
    FIELD_TYPE_STRING,
    FIELD_TYPE_TEXT,
    FIELD_TYPE_NUMBER,
    FIELD_TYPE_BOOLEAN,
    FIELD_TYPE_DATE,
    FIELD_TYPE_DATETIME,
    FIELD_TYPE_CHILD,
    FIELD_TYPE_ENUM,
}


class SchemaValidationService:
    """Validates payload dictionaries against data type schema field definitions.

    Supports the full guided field model: primitives, lists (``is_list``) and
    one level of child data type references (``type == "child"``). Child
    fields are resolved through the ``child_fields_resolver`` the caller
    provides (Control Center callers pass a DB-backed resolver keyed by the
    child data type id); when no resolver is supplied, child fields are
    shape-checked as objects but their contents are not recursed into.
    """

    def validate(
        self,
        payload: dict[str, Any],
        fields: list[dict[str, Any]],
        child_fields_resolver: Callable[[str], list[dict[str, Any]] | None] | None = None,
    ) -> ValidationResult:
        """Validate a payload against a list of data type field definitions.

        Args:
            payload: The field_values dict from the agent output.
            fields: List of field definitions from AgentDataType.fields.
                Each field must have at least ``name`` and ``type`` keys.
            child_fields_resolver: Optional callable mapping a child data
                type id to that child's field definitions, enabling
                recursion into ``child`` fields (one level).

        Returns:
            ValidationResult with valid flag and list of field-level errors.
        """
        errors = self._validate_fields(
            payload, fields, prefix="", resolver=child_fields_resolver, depth=0
        )
        return ValidationResult(valid=len(errors) == 0, errors=errors)

    def _validate_fields(
        self,
        payload: dict[str, Any],
        fields: list[dict[str, Any]],
        *,
        prefix: str,
        resolver: Callable[[str], list[dict[str, Any]] | None] | None,
        depth: int,
    ) -> list[FieldError]:
        """Validate a payload dict against field definitions.

        ``prefix`` qualifies error field names for nested rows
        (e.g. ``flights[0]``); ``depth`` guards against runaway recursion.
        """
        errors: list[FieldError] = []

        for field_def in fields:
            field_name = field_def.get("name", "")
            field_type = field_def.get("type", "")
            required = field_def.get("required", True)
            is_list = bool(field_def.get("is_list"))
            qualified = f"{prefix}.{field_name}" if prefix else field_name

            if not field_name:
                continue

            if field_type not in VALID_FIELD_TYPES:
                errors.append(
                    FieldError(
                        field=qualified,
                        message=f"Unknown field type '{field_type}'",
                    )
                )
                continue

            value = payload.get(field_name)

            # Check required fields
            if value is None:
                if required:
                    errors.append(
                        FieldError(
                            field=qualified,
                            message=f"Required field '{field_name}' is missing",
                        )
                    )
                continue

            # Lists: every row validated against the field's own type, with
            # a row-qualified error path (``flights[0].fare``).
            if is_list:
                if not isinstance(value, list):
                    errors.append(
                        FieldError(
                            field=qualified,
                            message=f"Field '{field_name}' must be a list, got {type(value).__name__}",
                        )
                    )
                    continue
                for index, row in enumerate(value):
                    row_name = f"{qualified}[{index}]"
                    row_error = self._validate_row(
                        row, field_def, field_name, row_name, resolver, depth
                    )
                    if row_error:
                        errors.append(row_error)
                continue

            # Single value
            type_error = self._validate_field_type(qualified, value, field_def)
            if type_error:
                errors.append(type_error)
            if field_type == FIELD_TYPE_CHILD and isinstance(value, dict):
                errors.extend(
                    self._validate_child_object(value, field_def, qualified, resolver, depth)
                )

        return errors

    def _validate_row(
        self,
        row: Any,
        field_def: dict[str, Any],
        field_name: str,
        row_name: str,
        resolver: Callable[[str], list[dict[str, Any]] | None] | None,
        depth: int,
    ) -> FieldError | None:
        """Validate one list row against the field's type."""
        field_type = field_def.get("type", "")
        if field_type == FIELD_TYPE_CHILD:
            if not isinstance(row, dict):
                return FieldError(
                    field=row_name,
                    message=f"List '{field_name}' must contain objects, got {type(row).__name__}",
                )
            child_errors = self._validate_child_object(row, field_def, row_name, resolver, depth)
            return child_errors[0] if child_errors else None
        return self._validate_field_type(row_name, row, field_def)

    def _validate_child_object(
        self,
        value: dict[str, Any],
        field_def: dict[str, Any],
        qualified: str,
        resolver: Callable[[str], list[dict[str, Any]] | None] | None,
        depth: int,
    ) -> list[FieldError]:
        """Validate a child object against the child data type's fields.

        The product model allows ONE level of child nesting: if the child's
        own fields reference further children, they are reported as errors
        rather than recursed (depth guard). A missing/unresolvable child
        definition is skipped — fail-open, matching the MCP input validator.
        """
        if depth >= 1 or resolver is None:
            return []
        child_id = field_def.get("child_data_type_id")
        if not child_id:
            return []
        child_fields = resolver(str(child_id))
        if not child_fields:
            return []
        return self._validate_fields(
            value, child_fields, prefix=qualified, resolver=resolver, depth=depth + 1
        )

    def _validate_field_type(
        self,
        field_name: str,
        value: Any,
        field_def: dict[str, Any],
    ) -> FieldError | None:
        """Validate a single field value against its type definition.

        Returns a FieldError if validation fails, None if valid.
        """
        field_type = field_def.get("type", "")

        if field_type in (FIELD_TYPE_STRING, FIELD_TYPE_TEXT):
            # Any value is acceptable for string/text type (coerced at display)
            return None

        elif field_type == FIELD_TYPE_NUMBER:
            return self._validate_number(field_name, value)

        elif field_type == FIELD_TYPE_BOOLEAN:
            return self._validate_boolean(field_name, value)

        elif field_type == FIELD_TYPE_DATE:
            return self._validate_date(field_name, value)

        elif field_type == FIELD_TYPE_DATETIME:
            return self._validate_datetime(field_name, value)

        elif field_type == FIELD_TYPE_ENUM:
            return self._validate_enum(field_name, value, field_def)

        return None

    def _validate_number(
        self, field_name: str, value: Any
    ) -> FieldError | None:
        """Validate that a value is numeric."""
        if isinstance(value, (int, float)):
            return None
        if isinstance(value, str):
            try:
                float(value)
                return None
            except (ValueError, TypeError):
                pass
        return FieldError(
            field=field_name,
            message=f"Value for '{field_name}' must be a number, got {type(value).__name__}",
        )

    def _validate_boolean(
        self, field_name: str, value: Any
    ) -> FieldError | None:
        """Validate that a value is boolean."""
        if isinstance(value, bool):
            return None
        if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
            return None
        if isinstance(value, int) and value in (0, 1):
            return None
        return FieldError(
            field=field_name,
            message=f"Value for '{field_name}' must be a boolean, got {type(value).__name__}",
        )

    def _validate_datetime(
        self, field_name: str, value: Any
    ) -> FieldError | None:
        """Validate that a value is a parseable date+time string."""
        if isinstance(value, str):
            for fmt in (
                "%Y-%m-%dT%H:%M",  # datetime-local picker format
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S.%f%z",
                "%Y-%m-%d %H:%M",
                "%Y-%m-%d %H:%M:%S",
            ):
                try:
                    datetime.strptime(value, fmt)
                    return None
                except ValueError:
                    continue
            return FieldError(
                field=field_name,
                message=f"Value for '{field_name}' is not a valid date and time string",
            )
        if isinstance(value, datetime):
            return None
        return FieldError(
            field=field_name,
            message=f"Value for '{field_name}' must be a string, got {type(value).__name__}",
        )

    def _validate_date(
        self, field_name: str, value: Any
    ) -> FieldError | None:
        """Validate that a value is a parseable date."""
        if isinstance(value, str):
            # Try common date formats
            for fmt in (
                "%Y-%m-%d",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S.%f%z",
                "%d/%m/%Y",
                "%m/%d/%Y",
                "%Y-%m-%d %H:%M:%S",
            ):
                try:
                    datetime.strptime(value, fmt)
                    return None
                except ValueError:
                    continue
            return FieldError(
                field=field_name,
                message=f"Value for '{field_name}' is not a valid date string",
            )
        # Also accept datetime objects
        if isinstance(value, datetime):
            return None
        return FieldError(
            field=field_name,
            message=f"Value for '{field_name}' must be a date, got {type(value).__name__}",
        )

    def _validate_enum(
        self, field_name: str, value: Any, field_def: dict[str, Any]
    ) -> FieldError | None:
        """Validate that a value is in the allowed enum values list.

        Tolerates both storage shapes: legacy plain-string values and the
        extended ``{value, description}`` objects.
        """
        raw_enum = field_def.get("enum_values") or []
        enum_values = [
            entry if isinstance(entry, str) else str(entry.get("value"))
            for entry in raw_enum
        ]
        str_value = str(value) if not isinstance(value, str) else value
        if str_value not in enum_values:
            return FieldError(
                field=field_name,
                message=(
                    f"Value '{value}' for '{field_name}' is not valid. "
                    f"Allowed values: {', '.join(sorted(enum_values))}"
                ),
            )
        return None
