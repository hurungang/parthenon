"""MCP tool-call input validation against the tool's registered input schema.

Called by Control Center's ``/internal/mcp/proxy-tool`` choke point BEFORE the
call is forwarded to the MCP server. When the model hallucinates an argument
shape (wrong key, missing required field, bad enum value), the exact schema
error is returned to the agent so it can correct and retry — instead of the
server's generic runtime failure ("Passenger name must not be empty").

Supported subset (matches what MCP tool schemas in this deployment use):
``type``, ``properties``, ``required``, ``items``, ``enum``, ``format``
(date), ``additionalProperties``. Unknown/undeclared argument keys are
reported when the schema defines properties and does not explicitly opt into
additional properties — hallucinated keys are the most common LLM mistake and
JSON-Schema's default permissiveness would silently let them through while
required-field validation fails with a less specific message.

Fail-open: a missing, empty, or non-object schema validates without errors
(the MCP server remains the authority for what it actually accepts).
"""
from __future__ import annotations

import difflib
import re
from typing import Any

_TYPE_NAMES = {
    "string": "a string",
    "number": "a number",
    "integer": "an integer",
    "boolean": "a boolean",
    "object": "an object",
    "array": "an array",
    "null": "null",
}

# Structured keys the platform/model adds for routing — never reported as
# "unexpected" even when the schema omits them.
_INVISIBLE_KEYS = frozenset()


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if value is None:
        return "null"
    return type(value).__name__


def _is_type(value: Any, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return _type_of(value) == expected


def _closest_key(name: str, known: list[str]) -> str | None:
    matches = difflib.get_close_matches(name, known, n=1, cutoff=0.6)
    return matches[0] if matches else None


def validate_mcp_tool_input(
    tool_name: str,
    args: Any,
    input_schema: Any,
) -> list[str]:
    """Validate tool-call arguments against the tool's registered input schema.

    Returns a list of human-readable, path-qualified problems (empty when the
    input satisfies the schema or the schema cannot be checked). The list is
    joined into the tool-call error returned to the agent, so the model can
    correct the arguments and retry.
    """
    if not isinstance(input_schema, dict) or not input_schema:
        return []
    if not isinstance(args, dict):
        return [f"arguments must be an object, got {_type_of(args)}"]

    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        properties = {}
    required = input_schema.get("required")
    required_set = set(required) if isinstance(required, list) else set()
    # Tool-call semantics: an argument key the schema does not define is a
    # hallucination and is reported for correction unless the schema
    # explicitly opts into additional properties.
    additional_allowed = input_schema.get("additionalProperties") is True

    problems: list[str] = []
    _validate_object(
        tool_name, args, properties, required_set, problems, depth=0,
        additional_allowed=additional_allowed,
    )
    return problems


def _validate_object(
    tool_name: str,
    obj: dict[str, Any],
    properties: dict[str, Any],
    required_set: set[str],
    problems: list[str],
    *,
    depth: int,
    path_prefix: str = "",
    additional_allowed: bool = False,
) -> None:
    if depth > 3:
        return  # bounded: the product models one level of child data types

    # Missing required keys (checked against the ARGUMENT dict, not the
    # property list, so absent optionals never false-positive).
    for name in sorted(required_set):
        if name not in obj or obj[name] is None:
            problems.append(
                f"{_path(path_prefix, name)} is required but missing"
                if path_prefix
                else f"{name} is required but missing"
            )

    # Unknown keys — hallucinated arguments. Reported unless the schema
    # explicitly opts into additional properties.
    known = list(properties.keys())
    if not additional_allowed and properties:
        for name in obj:
            if name in properties or name in _INVISIBLE_KEYS:
                continue
            message = f"unexpected property '{name}' (not defined in the tool schema)"
            suggestion = _closest_key(name, known)
            if suggestion:
                message += f" — did you mean '{suggestion}'?"
            problems.append(_qualified(path_prefix, name, message))

    for name, value in obj.items():
        prop = properties.get(name)
        if not isinstance(prop, dict):
            continue
        path = _path(path_prefix, name)
        _validate_value(
            tool_name, name, value, prop, problems, depth, path,
            additional_allowed=additional_allowed,
        )


def _validate_value(
    tool_name: str,
    name: str,
    value: Any,
    prop: dict[str, Any],
    problems: list[str],
    depth: int,
    path: str,
    *,
    additional_allowed: bool = False,
) -> None:
    if value is None:
        return  # null == "not provided"; required handling covers semantics

    expected_type = prop.get("type")
    if expected_type == "integer":
        expected_type = "number"
    if expected_type and not _is_type(value, expected_type):
        problems.append(
            f"{path} must be {_TYPE_NAMES.get(expected_type, expected_type)}, "
            f"got {_type_of(value)}"
        )
        return

    if expected_type == "string" and isinstance(value, str) and prop.get("format") == "date":
        if not _is_iso_date(value):
            problems.append(f"{path} must be a date in YYYY-MM-DD format, got '{value}'")

    if expected_type == "string" and isinstance(value, str) and prop.get("format") == "date-time":
        if not _is_iso_datetime(value):
            problems.append(
                f"{path} must be a date and time in YYYY-MM-DDTHH:MM format, got '{value}'"
            )

    enum_values = prop.get("enum")
    if isinstance(enum_values, list) and enum_values:
        if value not in enum_values:
            problems.append(
                f"{path} must be one of {', '.join(str(v) for v in enum_values)}, "
                f"got '{value}'"
            )

    if expected_type == "array" and isinstance(value, list):
        items = prop.get("items")
        if isinstance(items, dict):
            item_props = items.get("properties")
            item_required = items.get("required")
            required_set = set(item_required) if isinstance(item_required, list) else set()
            if isinstance(item_props, dict) and item_props:
                item_additional = items.get("additionalProperties") is True
                for idx, item in enumerate(value):
                    if isinstance(item, dict):
                        _validate_object(
                            tool_name,
                            item,
                            item_props,
                            required_set,
                            problems,
                            depth=depth + 1,
                            path_prefix=f"{path}[{idx}]",
                            additional_allowed=item_additional,
                        )
                    else:
                        problems.append(
                            f"{path}[{idx}] must be an object, got {_type_of(item)}"
                        )
            else:
                # Primitive items — type/enum checks per element.
                item_type = items.get("type")
                if item_type == "integer":
                    item_type = "number"
                item_enum = items.get("enum")
                for idx, item in enumerate(value):
                    item_path = f"{path}[{idx}]"
                    if item_type and not _is_type(item, item_type):
                        problems.append(
                            f"{item_path} must be "
                            f"{_TYPE_NAMES.get(item_type, item_type)}, "
                            f"got {_type_of(item)}"
                        )
                    elif isinstance(item_enum, list) and item_enum and item not in item_enum:
                        problems.append(
                            f"{item_path} must be one of "
                            f"{', '.join(str(v) for v in item_enum)}, got '{item}'"
                        )


def _is_iso_date(value: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", value))


def _is_iso_datetime(value: str) -> bool:
    # ``datetime-local`` inputs store ``YYYY-MM-DDTHH:MM`` (seconds optional).
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$", value))


def _path(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def _qualified(prefix: str, name: str, message: str) -> str:
    return f"{prefix}.{name} {message}" if prefix else f"{name} {message}"
