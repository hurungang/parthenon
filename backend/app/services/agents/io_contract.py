"""Pure contract layer for agent input/output contracts.

This module is the **single origin of contract truth** for the
``unified-agent-io-contract`` change. It is deliberately pure:

* no SQLAlchemy import, no session, no datastore access;
* no settings, no HTTP client, no identity token;
* the only dependency is the pure data-type canonicalizer
  (:mod:`app.services.data_types.schema_canonicalizer`), which converts
  between a data type's canonical definition and its guided projection.

Both services import it: Control Center resolves contracts and enforces the
invariants on the write path; Agent Runtime consumes the resolved snapshot and
builds the result envelope in memory.

Contents
--------
* :class:`DeclaredResultType` — product vocabulary (``typed``, ``text``;
  legacy ``auto``/``markdown``/``json`` read as ``text``).
* :class:`ContractSource` — where a contract came from (``data_type``,
  ``legacy_schema``, ``none``).
* :func:`normalize_declared_result_type` — stored value → declared type,
  including the legacy ``auto`` value.
* :func:`normalize_legacy_contract` — the *only* read path for legacy states.
* :func:`assert_contract_invariants` — save-time invariant checks with
  field-specific problems.
* :class:`ContractSnapshot` / :func:`build_contract_snapshot` /
  :func:`resolve_contract` — the immutable read-only snapshot handed to Agent
  Runtime, with one level of child expansion.
* :func:`is_scriptable_result_type` / :func:`classify_boundary` /
  :func:`boundaries_allow_fully_scripted` — advisory scriptability verdicts.
  The binding verdict for a ``fully_scripted`` claim stays with plan
  validation in Control Center.
* :func:`build_result_envelope` / :func:`normalize_result_envelope` /
  :func:`validate_envelope` — envelope construction and validation. The
  Pydantic models live in :mod:`app.schemas.result_envelope`; this module is
  the single import surface for the helpers.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field as dataclass_field
from enum import Enum
from typing import Any

from app.services.data_types import schema_canonicalizer as canonical

__all__ = [
    "ENVELOPE_VERSION",
    "BoundaryClassification",
    "ContractInvariantError",
    "ContractProblem",
    "ContractSnapshot",
    "ContractSource",
    "DeclaredResultType",
    "DataTypeReference",
    "EnvelopeValidationError",
    "LegacyContract",
    "ResolvedContract",
    "assert_contract_invariants",
    "boundaries_allow_fully_scripted",
    "build_contract_snapshot",
    "build_output_json_schema",
    "build_output_schema_prompt",
    "build_result_envelope",
    "classify_boundary",
    "describe_agent_contract",
    "expand_child_references",
    "is_conversational_input_type",
    "is_envelope_shaped",
    "is_scriptable_result_type",
    "normalize_declared_result_type",
    "normalize_legacy_contract",
    "normalize_result_envelope",
    "resolve_contract",
    "resolve_stored_result_type",
    "result_contract_mismatches",
    "snapshot_from_context",
    "validate_envelope",
]

#: Version marker of the envelope shape (a shape version, not a schema history).
ENVELOPE_VERSION = "agent-result/1"

#: Stored legacy value that is never offered for new configurations.
LEGACY_AUTO = "auto"


class DeclaredResultType(str, Enum):
    """Product vocabulary for the declared result type.

    Simplified vocabulary (operator amendment): ``typed`` and ``text`` are the
    only values a new or edited configuration may hold. ``text`` covers what
    ``markdown`` used to (chat/results still render it as markdown); ``json``
    folds into ``typed`` (``typed`` is the only scriptable type). The stored
    columns additionally keep the legacy ``auto`` / ``markdown`` / ``json``
    values; they are normalised to ``text`` on read and never written by a new
    configuration.
    """

    text = "text"
    typed = "typed"


#: Legacy stored values that read as ``text`` under the simplified vocabulary.
LEGACY_TEXT_RESULT_TYPES = frozenset({"markdown", "json"})


class ContractSource(str, Enum):
    """Origin of a resolved contract."""

    data_type = "data_type"
    legacy_schema = "legacy_schema"
    none = "none"


class BoundaryClassification(str, Enum):
    """Advisory scriptability classification of one boundary."""

    scriptable = "scriptable"
    semantic = "semantic"
    not_a_boundary = "not_a_boundary"


# ── tiny duck-typing helpers (ORM rows, dicts and Pydantic models all work) ──


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    try:
        return getattr(obj, name, default)
    except Exception:  # pragma: no cover — defensive for lazy relationships
        return default


def _value(raw: Any) -> Any:
    """Return the plain value of a string-Enum member (str stays a str)."""
    return getattr(raw, "value", raw)


def _text(raw: Any) -> str | None:
    """Return a stripped non-empty string, or ``None``."""
    value = _value(raw)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def is_conversational_input_type(input_type: Any) -> bool:
    """True when the agent's input type is ``conversation``."""
    return _text(input_type) == "conversation"


def _uuid_text(raw: Any) -> str | None:
    return _text(raw)


# ── declared-result-type normalisation ───────────────────────────────────────


def normalize_declared_result_type(
    stored: Any,
    input_type: Any = None,
    *,
    has_output_data_type: bool | None = None,
) -> DeclaredResultType:
    """Map a stored result-type value to the declared result type.

    Resolution matrix (the adapter is *not* applied here — this is the pure
    normalisation used by both the adapter and the write path), under the
    simplified vocabulary:

    * conversational agents — always ``text`` (the output setting is fixed
      automatic; legacy rows read as text too, chat rendering is unchanged);
    * ``markdown`` / ``json`` legacy values read as ``text`` (``text`` now
      covers markdown, ``json`` folded into ``typed`` semantics → text when
      stored without a contract);
    * ``auto`` (or an absent/unknown value) reads as ``text``;
    * ``typed`` with a known-absent output data type reads as ``text``
      (the legacy "typed without a data type" state);
    * otherwise the stored explicit value is returned unchanged.

    The function never raises and is deterministic for a given input.
    """
    if is_conversational_input_type(input_type):
        return DeclaredResultType.text

    raw = _text(stored)
    if raw is None or raw == LEGACY_AUTO or raw in LEGACY_TEXT_RESULT_TYPES:
        return DeclaredResultType.text
    try:
        declared = DeclaredResultType(raw)
    except ValueError:
        # Unknown/absent stored value → deterministic task-agent default.
        return DeclaredResultType.text
    if declared is DeclaredResultType.typed and has_output_data_type is False:
        return DeclaredResultType.text
    return declared


# ── legacy adapter (the single read path for legacy states) ──────────────────


@dataclass(frozen=True)
class LegacyContract:
    """Read-only view of an agent type's contract, including legacy markers.

    Everything here is *derived*: the adapter never writes back and never
    rewrites a stored value.
    """

    declared_result_type: DeclaredResultType
    source: ContractSource
    stored_result_type: str | None
    legacy: bool
    legacy_reasons: tuple[str, ...] = ()
    legacy_auto: bool = False
    typed_without_data_type: bool = False
    legacy_input_schema: bool = False
    legacy_output_schema: bool = False
    attached_data_type_not_enforced: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "declared_result_type": self.declared_result_type.value,
            "source": self.source.value,
            "stored_result_type": self.stored_result_type,
            "legacy": self.legacy,
            "legacy_reasons": list(self.legacy_reasons),
            "legacy_auto": self.legacy_auto,
            "typed_without_data_type": self.typed_without_data_type,
            "legacy_input_schema": self.legacy_input_schema,
            "legacy_output_schema": self.legacy_output_schema,
            "attached_data_type_not_enforced": self.attached_data_type_not_enforced,
        }


def normalize_legacy_contract(
    *,
    stored_result_type: Any = None,
    input_type: Any = None,
    input_schema: Any = None,
    output_schema: Any = None,
    input_data_type_id: Any = None,
    output_data_type_id: Any = None,
) -> LegacyContract:
    """The only read path for legacy result types and legacy free-text schemas.

    * ``auto`` / ``markdown`` / ``json`` → ``text`` under the simplified
      vocabulary (never reclassified from content — a markdown-looking body is
      still text);
    * ``typed`` with no data type → ``text``;
    * a legacy free-text ``input_schema`` / ``output_schema`` is surfaced as a
      read-only :attr:`ContractSource.legacy_schema` contract (never enforced);
    * an attached data type on a legacy ``auto``/``typed-without-data-type``
      row is surfaced (identity only) and flagged as not enforced;
    * an absent stored value falls back to the legacy behaviour.

    Nothing is written back; the stored values are returned unchanged in
    ``stored_result_type``.
    """
    conversational = is_conversational_input_type(input_type)
    raw_stored = _text(stored_result_type)

    declared = normalize_declared_result_type(
        stored_result_type,
        input_type,
        has_output_data_type=bool(output_data_type_id),
    )

    legacy_auto = (not conversational) and raw_stored == LEGACY_AUTO
    typed_without_data_type = (
        not conversational
        and raw_stored == DeclaredResultType.typed.value
        and not output_data_type_id
    )
    legacy_input_schema = isinstance(input_schema, dict) and bool(input_schema)
    legacy_output_schema = isinstance(output_schema, dict) and bool(output_schema)

    enforced_typed = declared is DeclaredResultType.typed and bool(output_data_type_id)
    attached_data_type_not_enforced = bool(output_data_type_id) and not enforced_typed

    if enforced_typed:
        source = ContractSource.data_type
    elif legacy_output_schema:
        source = ContractSource.legacy_schema
    else:
        source = ContractSource.none

    reasons: list[str] = []
    if legacy_auto:
        reasons.append("legacy_auto")
    if typed_without_data_type:
        reasons.append("typed_without_data_type")
    if legacy_input_schema:
        reasons.append("legacy_input_schema")
    if legacy_output_schema:
        reasons.append("legacy_output_schema")
    if attached_data_type_not_enforced:
        reasons.append("attached_data_type_not_enforced")

    return LegacyContract(
        declared_result_type=declared,
        source=source,
        stored_result_type=raw_stored,
        legacy=bool(reasons),
        legacy_reasons=tuple(reasons),
        legacy_auto=legacy_auto,
        typed_without_data_type=typed_without_data_type,
        legacy_input_schema=legacy_input_schema,
        legacy_output_schema=legacy_output_schema,
        attached_data_type_not_enforced=attached_data_type_not_enforced,
    )


# ── contract invariants (save-time, field-specific) ──────────────────────────


@dataclass(frozen=True)
class ContractProblem:
    """One field-specific contract invariant problem."""

    field: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "message": self.message}


class ContractInvariantError(ValueError):
    """Raised when a caller wants an exception instead of a problem list."""

    def __init__(self, problems: Sequence[ContractProblem]) -> None:
        self.problems = list(problems)
        message = "; ".join(f"{p.field}: {p.message}" for p in self.problems)
        super().__init__(message or "Invalid agent I/O contract")


def _reference_problems(
    *,
    field: str,
    reference_id: Any,
    exists: bool | None,
    same_tenant: bool | None,
) -> list[ContractProblem]:
    if reference_id is None:
        return []
    if exists is False:
        return [
            ContractProblem(
                field,
                "the referenced data type was not found in this workspace "
                "(reference error, not a silent null)",
            )
        ]
    if same_tenant is False:
        return [
            ContractProblem(
                field,
                "the referenced data type belongs to another workspace; "
                "data type contracts must resolve inside the calling tenant",
            )
        ]
    return []


def assert_contract_invariants(
    *,
    input_type: Any,
    result_type: Any = None,
    input_data_type_id: Any = None,
    output_data_type_id: Any = None,
    input_schema: Any = None,
    output_schema: Any = None,
    input_data_type_exists: bool | None = None,
    output_data_type_exists: bool | None = None,
    input_data_type_same_tenant: bool | None = None,
    output_data_type_same_tenant: bool | None = None,
    input_description: Any = None,
) -> list[ContractProblem]:
    """Return the field-specific invariant problems for a save.

    The caller passes the **effective** configuration (provided values applied
    on top of the stored row) plus, when it has resolved them, the existence /
    same-tenant verdicts for the referenced data types. An empty list means the
    configuration is saveable.

    Invariants (enforced on save only — legacy rows are never invalidated
    retroactively), under the simplified vocabulary:

    * ``typed`` requires an output data type; ``text`` (or any non-typed
      result type) must not carry a data type;
    * an input data type is only valid on a non-conversational agent whose
      ``input_type`` is ``typed``; ``input_type='typed'`` requires an input
      data type;
    * ``input_type='text'`` requires a non-empty ``input_description``;
    * a conversational agent has no selectable result type (effective
      ``text``), no input data type and no output data type;
    * legacy vocabulary values (``auto``/``markdown``/``json``) are rejected
      for new and edited task-agent configurations;
    * every referenced data type must exist in the calling tenant.
    """
    problems: list[ContractProblem] = []
    conversational = is_conversational_input_type(input_type)
    raw_result = _text(result_type)
    raw_input_type = _text(input_type)
    has_input_dt = input_data_type_id is not None
    has_output_dt = output_data_type_id is not None

    if conversational:
        if raw_result not in (
            None,
            LEGACY_AUTO,
            DeclaredResultType.text.value,
        ):
            problems.append(
                ContractProblem(
                    "output_type",
                    "a conversational agent has no result-type setting; the "
                    "effective result type is always text",
                )
            )
        if has_input_dt:
            problems.append(
                ContractProblem(
                    "input_data_type_id",
                    "cannot be set when input_type is 'conversation' — "
                    "conversational agents carry no data-type contract",
                )
            )
        if has_output_dt:
            problems.append(
                ContractProblem(
                    "output_data_type_id",
                    "cannot be set when input_type is 'conversation' — "
                    "conversational agents carry no data-type contract",
                )
            )
        return problems

    # ── task agents ────────────────────────────────────────────────────────
    if raw_result in (LEGACY_AUTO,) or raw_result in LEGACY_TEXT_RESULT_TYPES:
        problems.append(
            ContractProblem(
                "output_type",
                "'%s' is no longer available for new or edited task agents; "
                "choose text or typed explicitly" % (raw_result,),
            )
        )
        return problems

    if raw_result is not None and raw_result != DeclaredResultType.typed.value and raw_result != DeclaredResultType.text.value:
        problems.append(
            ContractProblem(
                "output_type",
                "unknown result type '%s'; the supported vocabulary is "
                "'typed' and 'text'" % (raw_result,),
            )
        )
        return problems

    if raw_result == DeclaredResultType.typed.value:
        if not has_output_dt:
            problems.append(
                ContractProblem(
                    "output_data_type_id",
                    "a typed result requires an output data type",
                )
            )
    elif has_output_dt:
        problems.append(
            ContractProblem(
                "output_data_type_id",
                "a data type requires the typed result type — set "
                "output_type to 'typed' or remove the data type "
                "(no silent conversion)",
            )
        )

    allowed_input_types = {"none", "text", "typed"}
    if raw_input_type is not None and raw_input_type not in (
        allowed_input_types | {"conversation"}
    ):
        problems.append(
            ContractProblem(
                "input_type",
                "unknown input type '%s'; the supported vocabulary is "
                "'none', 'text', 'typed' (and 'conversation' for "
                "conversational agents)" % (raw_input_type,),
            )
        )

    if raw_input_type == "text" and not _text(input_description):
        problems.append(
            ContractProblem(
                "input_description",
                "input_type 'text' requires an input description "
                "explaining what to provide",
            )
        )
    if raw_input_type == "text" and has_input_dt:
        problems.append(
            ContractProblem(
                "input_data_type_id",
                "a text input carries no data type — clear input_data_type_id",
            )
        )

    if has_input_dt and raw_input_type != "typed":
        if raw_input_type != "text":  # the text-specific problem already fired
            problems.append(
                ContractProblem(
                    "input_data_type_id",
                    "an input data type requires input_type 'typed'",
                )
            )
    if raw_input_type == "typed" and not has_input_dt:
        problems.append(
            ContractProblem(
                "input_data_type_id",
                "input_type 'typed' requires an input data type",
            )
        )

    problems.extend(
        _reference_problems(
            field="input_data_type_id",
            reference_id=input_data_type_id,
            exists=input_data_type_exists,
            same_tenant=input_data_type_same_tenant,
        )
    )
    problems.extend(
        _reference_problems(
            field="output_data_type_id",
            reference_id=output_data_type_id,
            exists=output_data_type_exists,
            same_tenant=output_data_type_same_tenant,
        )
    )
    return problems


# ── scriptability classifier ─────────────────────────────────────────────────


_SCRIPTABLE_RESULT_TYPES = frozenset({DeclaredResultType.typed})


def is_scriptable_result_type(result_type: Any, *, input_type: Any = None) -> bool:
    """Whether a declared result type is scriptable (only ``typed``) or semantic.

    Classification follows the **declared** type only — never the payload's
    appearance. A legacy value (``auto``/``markdown``/``json``) resolves
    through the normalisation first (always ``text`` now), so it is never
    silently scriptable.
    """
    declared = normalize_declared_result_type(result_type, input_type)
    return declared in _SCRIPTABLE_RESULT_TYPES


def classify_boundary(
    result_type: Any,
    *,
    input_type: Any = None,
    delegated: bool = False,
) -> BoundaryClassification:
    """Classify one boundary from its declared result type.

    A conversational turn is not a workflow boundary at all; a delegated
    hand-off follows the child's declared type (pass the child's value).
    """
    if is_conversational_input_type(input_type):
        return BoundaryClassification.not_a_boundary
    declared = normalize_declared_result_type(result_type, input_type)
    if declared in _SCRIPTABLE_RESULT_TYPES:
        return BoundaryClassification.scriptable
    return BoundaryClassification.semantic


def boundaries_allow_fully_scripted(boundaries: Iterable[Any]) -> bool:
    """Advisory check: every supplied boundary is typed (the only scriptable type).

    Accepts declared result types (strings/enums), boundary classifications,
    or :class:`ContractSnapshot` objects. The binding verdict on a
    ``fully_scripted`` claim remains Control Center plan validation.
    """
    items = list(boundaries)
    if not items:
        return False
    for item in items:
        if isinstance(item, ContractSnapshot):
            if item.conversational:
                return False
            if item.output_boundary is not BoundaryClassification.scriptable:
                return False
            continue
        if isinstance(item, BoundaryClassification):
            if item is not BoundaryClassification.scriptable:
                return False
            continue
        raw = _text(item)
        if raw in {member.value for member in BoundaryClassification}:
            if raw != BoundaryClassification.scriptable.value:
                return False
            continue
        if not is_scriptable_result_type(item):
            return False
    return True


# ── contract snapshot (one level of child expansion) ─────────────────────────


@dataclass(frozen=True)
class ResolvedContract:
    """One resolved side (input or output) of an agent's contract."""

    source: ContractSource = ContractSource.none
    enforced: bool = False
    schema: dict[str, Any] | None = None
    data_type_id: str | None = None
    data_type_slug: str | None = None
    data_type_name: str | None = None
    schema_version: int | None = None
    guided_representable: bool | None = None
    derived_from_fields: bool = False

    @property
    def present(self) -> bool:
        return self.source is not ContractSource.none

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source.value,
            "enforced": self.enforced,
            "schema": self.schema,
            "data_type_id": self.data_type_id,
            "data_type_slug": self.data_type_slug,
            "data_type_name": self.data_type_name,
            "schema_version": self.schema_version,
            "guided_representable": self.guided_representable,
            "derived_from_fields": self.derived_from_fields,
        }


@dataclass(frozen=True)
class DataTypeReference:
    """Identity of one data type assigned to an agent type (read projections)."""

    id: str | None
    name: str | None = None
    slug: str | None = None
    schema_version: int | None = None
    guided_representable: bool | None = None
    is_legacy_row: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "slug": self.slug,
            "schema_version": self.schema_version,
            "guided_representable": self.guided_representable,
            "is_legacy_row": self.is_legacy_row,
        }


@dataclass(frozen=True)
class ContractSnapshot:
    """Immutable, read-only contract snapshot handed to Agent Runtime.

    Contains the normalised declared result type, the resolved input/output
    contracts (JSON Schema with one level of child expansion and list
    markers), data-type identity, schema version, per-boundary scriptability
    verdicts, the schema-prompt block, and the legacy markers.
    """

    declared_result_type: DeclaredResultType
    conversational: bool = False
    input_contract: ResolvedContract = dataclass_field(default_factory=ResolvedContract)
    output_contract: ResolvedContract = dataclass_field(default_factory=ResolvedContract)
    input_boundary: BoundaryClassification = BoundaryClassification.not_a_boundary
    output_boundary: BoundaryClassification = BoundaryClassification.semantic
    schema_prompt: str | None = None
    legacy: bool = False
    legacy_reasons: tuple[str, ...] = ()
    stored_result_type: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "declared_result_type": self.declared_result_type.value,
            "conversational": self.conversational,
            "stored_result_type": self.stored_result_type,
            "input_contract": self.input_contract.as_dict(),
            "output_contract": self.output_contract.as_dict(),
            "input_boundary": self.input_boundary.value,
            "output_boundary": self.output_boundary.value,
            "schema_prompt": self.schema_prompt,
            "legacy": self.legacy,
            "legacy_reasons": list(self.legacy_reasons),
            "fully_scriptable": self.fully_scriptable,
        }

    @property
    def fully_scriptable(self) -> bool:
        """Advisory: does this agent's boundary permit ``fully_scripted``?"""
        return boundaries_allow_fully_scripted([self])


def _data_type_identity(data_type: Any) -> DataTypeReference:
    if data_type is None:
        return DataTypeReference(id=None)
    return DataTypeReference(
        id=_uuid_text(_get(data_type, "id")),
        name=_get(data_type, "name"),
        slug=_get(data_type, "slug"),
        schema_version=_get(data_type, "schema_version"),
        guided_representable=_get(data_type, "is_guided_representable"),
        is_legacy_row=not bool(_get(data_type, "schema")),
    )


def _resolve_data_type_definition(
    data_type: Any,
) -> tuple[dict[str, Any] | None, bool | None, bool]:
    """Return ``(schema, guided_representable, derived_from_fields)``.

    Uses the canonical definition when present (Phase 1 rule: ``schema`` wins)
    and falls back to a definition derived from the guided projection only for
    pre-change rows that have no canonical definition.
    """
    if data_type is None:
        return None, None, False
    raw_schema = _get(data_type, "schema")
    fields = _get(data_type, "fields")
    if isinstance(raw_schema, dict) and raw_schema:
        representable = _get(data_type, "is_guided_representable")
        if representable is None:
            representable = canonical.is_guided_representable(raw_schema)
        return raw_schema, bool(representable), False
    if isinstance(fields, list) and fields:
        schema, representable = canonical.resolve_definition(None, fields)
        return schema, representable, True
    return None, None, False


def _child_lookup(
    child_data_types: Mapping[str, Any] | Iterable[Any] | None,
) -> dict[str, Any]:
    if child_data_types is None:
        return {}
    if isinstance(child_data_types, Mapping):
        return {str(key): value for key, value in child_data_types.items()}
    lookup: dict[str, Any] = {}
    for item in child_data_types:
        key = _uuid_text(_get(item, "id"))
        if key:
            lookup[key] = item
    return lookup


def _expand_child_node(node: dict[str, Any], children: Mapping[str, Any]) -> dict[str, Any]:
    child_id = _uuid_text(node.get(canonical.CHILD_ID_KEY))
    child = children.get(child_id) if child_id else None
    expanded = copy.deepcopy(node)
    if child is None:
        # No rows supplied: keep the documented reference extension intact.
        return expanded

    definition, _representable, _derived = _resolve_data_type_definition(child)
    if definition is None:
        return expanded

    expanded["type"] = "object"
    expanded["properties"] = copy.deepcopy(definition.get("properties") or {})
    expanded["required"] = list(definition.get("required") or [])
    expanded["x-parthenon-child-expanded"] = True
    slug = _get(child, "slug")
    name = _get(child, "name")
    if isinstance(slug, str) and slug:
        expanded[canonical.CHILD_SLUG_KEY] = slug
    if isinstance(name, str) and name:
        expanded["title"] = name
    return expanded


def expand_child_references(
    schema: Mapping[str, Any] | None,
    child_data_types: Mapping[str, Any] | Iterable[Any] | None = None,
) -> dict[str, Any] | None:
    """Expand one level of child references into resolved properties.

    A child-bearing property (single or list) is replaced with the child data
    type's resolved top-level properties and required list, retaining the
    ``x-parthenon-data-type-id`` extension so consumers can still identify the
    child. The child's own child references are *not* expanded (one level
    only). When a child row is unavailable the property is returned unchanged.
    """
    if not isinstance(schema, Mapping):
        return None
    children = _child_lookup(child_data_types)
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return copy.deepcopy(dict(schema))

    expanded_schema = copy.deepcopy(dict(schema))
    expanded_properties: dict[str, Any] = {}
    for name, prop in properties.items():
        if not isinstance(prop, Mapping):
            expanded_properties[str(name)] = copy.deepcopy(prop)
            continue
        if prop.get("type") == "array":
            items = prop.get("items")
            if isinstance(items, Mapping) and canonical.CHILD_ID_KEY in items:
                new_prop = copy.deepcopy(dict(prop))
                new_prop["items"] = _expand_child_node(dict(items), children)
                expanded_properties[str(name)] = new_prop
                continue
            expanded_properties[str(name)] = copy.deepcopy(dict(prop))
            continue
        if prop.get("type") == "object" and canonical.CHILD_ID_KEY in prop:
            expanded_properties[str(name)] = _expand_child_node(dict(prop), children)
            continue
        expanded_properties[str(name)] = copy.deepcopy(dict(prop))
    expanded_schema["properties"] = expanded_properties
    return expanded_schema


def _render_type(prop: Mapping[str, Any], children: Mapping[str, Any]) -> str:
    if prop.get("type") == "array":
        items = prop.get("items")
        if isinstance(items, Mapping):
            return f"array of {_render_type(items, children)}"
        return "array"
    if prop.get("type") == "object":
        child_id = _uuid_text(prop.get(canonical.CHILD_ID_KEY))
        child = children.get(child_id) if child_id else None
        if child is not None:
            return f"object ({_get(child, 'name') or _get(child, 'slug') or child_id})"
        return "object"
    if prop.get("format") == "date":
        return "date"
    if prop.get("format") == "date-time":
        return "datetime"
    if isinstance(prop.get("enum"), list):
        return "enum"
    return str(prop.get("type") or "string")


def _append_schema_field_lines(
    lines: list[str],
    properties: Mapping[str, Any],
    required_names: set[str],
    children: Mapping[str, Any],
    *,
    indent: str = "",
) -> None:
    """Append prompt lines for one object level (expanded children included)."""
    for name, prop in properties.items():
        if not isinstance(prop, Mapping):
            continue
        required = name in required_names
        req_label = "**required**" if required else "optional"
        type_detail = f"**{_render_type(prop, children)}** ({req_label})"
        enum_values = prop.get("enum")
        if isinstance(enum_values, list) and enum_values:
            rendered: list[str] = []
            described = prop.get(canonical.ENUM_VALUES_KEY)
            descriptions: dict[str, str | None] = {}
            if isinstance(described, list):
                for entry in described:
                    if isinstance(entry, Mapping) and entry.get("value") is not None:
                        descriptions[str(entry["value"])] = entry.get("description")
            for value in enum_values:
                text = str(value)
                description = descriptions.get(text)
                rendered.append(f"`{text}`" + (f" ({description})" if description else ""))
            type_detail += " — allowed values: " + ", ".join(rendered)
        lines.append(f"{indent}- **{name}** ({type_detail})")
        description = prop.get("description")
        if isinstance(description, str) and description:
            lines.append(f"{indent}  {description}")

        # One level of child expansion only: a node marked expanded carries the
        # child's properties; its own child references stay unexpanded.
        if prop.get("x-parthenon-child-expanded") and isinstance(
            prop.get("properties"), Mapping
        ):
            _append_schema_field_lines(
                lines,
                prop["properties"],
                set(prop.get("required") or []),
                children,
                indent=indent + "  ",
            )
        elif prop.get("type") == "array":
            items = prop.get("items")
            if (
                isinstance(items, Mapping)
                and items.get("x-parthenon-child-expanded")
                and isinstance(items.get("properties"), Mapping)
            ):
                _append_schema_field_lines(
                    lines,
                    items["properties"],
                    set(items.get("required") or []),
                    children,
                    indent=indent + "  ",
                )


def build_output_schema_prompt(
    schema: Mapping[str, Any] | None,
    data_type_name: str | None = None,
    *,
    legacy: bool = False,
    child_data_types: Mapping[str, Any] | Iterable[Any] | None = None,
) -> str | None:
    """Build the system-prompt schema block from a resolved contract schema."""
    if not isinstance(schema, Mapping):
        return None
    properties = schema.get("properties")
    if not isinstance(properties, Mapping) or not properties:
        return None
    children = _child_lookup(child_data_types)
    required_names = set(schema.get("required") or [])
    label = data_type_name or "the declared contract"

    lines = ["## Required Output Format", ""]
    if legacy:
        lines.append(
            f"Your final result MUST be a JSON object matching the **{label}** "
            "legacy schema (read-only guidance — it is not enforced)."
        )
    else:
        lines.append(
            f"Your final result MUST be a JSON object matching the **{label}** schema."
        )
    lines.append("")
    _append_schema_field_lines(lines, properties, required_names, children)
    lines.append("")
    lines.append(
        "When you have finished reasoning and have all the information needed, "
        "respond with ONLY a valid JSON object matching this schema exactly. "
        "Do not include any explanation, markdown fences, or additional text — "
        "your entire final response must be the JSON object."
    )
    return "\n".join(lines)


def build_output_json_schema(
    schema: Mapping[str, Any] | None,
    title: str | None = None,
) -> dict[str, Any] | None:
    """Build the provider structured-output schema from a resolved contract."""
    if not isinstance(schema, Mapping):
        return None
    properties = schema.get("properties")
    if not isinstance(properties, Mapping) or not properties:
        return None
    provider_schema: dict[str, Any] = {
        "type": "object",
        "title": title or "AgentOutput",
        "properties": copy.deepcopy(dict(properties)),
    }
    required = [str(name) for name in (schema.get("required") or []) if str(name) in properties]
    if required:
        provider_schema["required"] = required
    return provider_schema


def _resolved_contract_for(
    data_type: Any,
    *,
    child_data_types: Mapping[str, Any] | Iterable[Any] | None,
    enforced: bool,
    legacy: bool = False,
) -> ResolvedContract:
    identity = _data_type_identity(data_type)
    definition, representable, derived = _resolve_data_type_definition(data_type)
    expanded = expand_child_references(definition, child_data_types) if definition else None
    source = (
        ContractSource.data_type
        if enforced
        else (ContractSource.legacy_schema if (legacy and expanded) else ContractSource.none)
    )
    return ResolvedContract(
        source=source,
        enforced=enforced,
        schema=expanded,
        data_type_id=identity.id,
        data_type_slug=identity.slug,
        data_type_name=identity.name,
        schema_version=identity.schema_version,
        guided_representable=representable,
        derived_from_fields=derived,
    )


def build_contract_snapshot(
    *,
    stored_result_type: Any = None,
    input_type: Any = None,
    input_data_type: Any = None,
    output_data_type: Any = None,
    input_schema: Any = None,
    output_schema: Any = None,
    child_data_types: Mapping[str, Any] | Iterable[Any] | None = None,
) -> ContractSnapshot:
    """Assemble the immutable read-only contract snapshot for one run.

    Deterministic: the same inputs always produce an equal snapshot. Performs
    no database access and never mutates the supplied rows. Child references
    are expanded exactly here (one level), using ``child_data_types`` when the
    caller has resolved them.
    """
    legacy = normalize_legacy_contract(
        stored_result_type=stored_result_type,
        input_type=input_type,
        input_schema=input_schema,
        output_schema=output_schema,
        input_data_type_id=_get(input_data_type, "id") if input_data_type else None,
        output_data_type_id=_get(output_data_type, "id") if output_data_type else None,
    )
    conversational = is_conversational_input_type(input_type)
    declared = legacy.declared_result_type

    if conversational:
        input_contract = ResolvedContract()
        output_contract = ResolvedContract()
        input_boundary = BoundaryClassification.not_a_boundary
        output_boundary = BoundaryClassification.not_a_boundary
        schema_prompt = None
    else:
        if input_data_type is not None:
            input_contract = _resolved_contract_for(
                input_data_type,
                child_data_types=child_data_types,
                enforced=True,
            )
        elif legacy.legacy_input_schema:
            input_contract = ResolvedContract(
                source=ContractSource.legacy_schema,
                enforced=False,
                schema=copy.deepcopy(input_schema),
            )
        else:
            input_contract = ResolvedContract()

        enforced_typed = declared is DeclaredResultType.typed and output_data_type is not None
        if output_data_type is not None:
            # Identity is always surfaced; the schema is only rendered for the
            # contract that actually applies (typed) — a legacy attached data
            # type stays readable but is not presented as an enforced contract.
            if enforced_typed:
                output_contract = _resolved_contract_for(
                    output_data_type,
                    child_data_types=child_data_types,
                    enforced=True,
                )
            else:
                output_contract = _resolved_contract_for(
                    output_data_type,
                    child_data_types=child_data_types,
                    enforced=False,
                )
        elif legacy.legacy_output_schema:
            output_contract = ResolvedContract(
                source=ContractSource.legacy_schema,
                enforced=False,
                schema=copy.deepcopy(output_schema),
            )
        else:
            output_contract = ResolvedContract()

        if enforced_typed:
            input_boundary = (
                BoundaryClassification.scriptable
                if input_contract.source is ContractSource.data_type
                else BoundaryClassification.semantic
            )
        elif input_contract.present:
            input_boundary = BoundaryClassification.semantic
        else:
            input_boundary = BoundaryClassification.not_a_boundary
        output_boundary = classify_boundary(declared, input_type=input_type)
        schema_prompt = (
            build_output_schema_prompt(
                output_contract.schema,
                output_contract.data_type_name,
                legacy=output_contract.source is ContractSource.legacy_schema,
                child_data_types=child_data_types,
            )
            if output_contract.schema
            else None
        )

    return ContractSnapshot(
        declared_result_type=declared,
        conversational=conversational,
        input_contract=input_contract,
        output_contract=output_contract,
        input_boundary=input_boundary,
        output_boundary=output_boundary,
        schema_prompt=schema_prompt,
        legacy=legacy.legacy,
        legacy_reasons=legacy.legacy_reasons,
        stored_result_type=legacy.stored_result_type,
    )


def resolve_contract(
    agent_type: Any,
    *,
    input_data_type: Any = None,
    output_data_type: Any = None,
    child_data_types: Mapping[str, Any] | Iterable[Any] | None = None,
) -> ContractSnapshot:
    """Resolve an agent configuration plus its data types into a snapshot.

    ``agent_type`` may be an ORM row, a dict, or any object exposing the
    contract columns. Explicitly passed data types win over relationship
    attributes (async callers resolve them in their own query).
    """
    if input_data_type is None:
        input_data_type = _get(agent_type, "input_data_type")
    if output_data_type is None:
        output_data_type = _get(agent_type, "output_data_type")
    return build_contract_snapshot(
        stored_result_type=_get(agent_type, "output_type"),
        input_type=_get(agent_type, "input_type"),
        input_data_type=input_data_type,
        output_data_type=output_data_type,
        input_schema=_get(agent_type, "input_schema"),
        output_schema=_get(agent_type, "output_schema"),
        child_data_types=child_data_types,
    )


def snapshot_from_context(context: Any) -> ContractSnapshot | None:
    """Rebuild the :class:`ContractSnapshot` carried on an agent-context payload.

    Control Center serialises the snapshot (``ContractSnapshot.as_dict``) into
    the internal execution-context response under ``contract``; Agent Runtime
    rebuilds it with this function. Pure: accepts a mapping or any object with
    a ``contract`` attribute. Returns ``None`` when the payload carries no
    contract block (legacy CC payload, optimization-mode context).
    """
    raw = _get(context, "contract")
    if not isinstance(raw, Mapping):
        return None

    declared_raw = _text(raw.get("declared_result_type"))
    try:
        declared = DeclaredResultType(declared_raw or "")
    except ValueError:
        declared = DeclaredResultType.text

    def _resolved(side: Any) -> ResolvedContract:
        if not isinstance(side, Mapping):
            return ResolvedContract()
        try:
            source = ContractSource(_text(side.get("source")) or "")
        except ValueError:
            source = ContractSource.none
        schema = side.get("schema")
        return ResolvedContract(
            source=source,
            enforced=bool(side.get("enforced")),
            schema=dict(schema) if isinstance(schema, Mapping) else None,
            data_type_id=_uuid_text(side.get("data_type_id")),
            data_type_slug=_text(side.get("data_type_slug")),
            data_type_name=_text(side.get("data_type_name")),
            schema_version=side.get("schema_version"),
            guided_representable=side.get("guided_representable"),
            derived_from_fields=bool(side.get("derived_from_fields")),
        )

    def _boundary(value: Any) -> BoundaryClassification:
        try:
            return BoundaryClassification(_text(value) or "")
        except ValueError:
            return BoundaryClassification.not_a_boundary

    legacy_reasons_raw = raw.get("legacy_reasons")
    return ContractSnapshot(
        declared_result_type=declared,
        conversational=bool(raw.get("conversational")),
        input_contract=_resolved(raw.get("input_contract")),
        output_contract=_resolved(raw.get("output_contract")),
        input_boundary=_boundary(raw.get("input_boundary")),
        output_boundary=_boundary(raw.get("output_boundary")),
        schema_prompt=_text(raw.get("schema_prompt")),
        legacy=bool(raw.get("legacy")),
        legacy_reasons=tuple(
            str(reason)
            for reason in (legacy_reasons_raw or [])
            if isinstance(reason, str)
        ),
        stored_result_type=_text(raw.get("stored_result_type")),
    )


def resolve_stored_result_type(
    *,
    recorded: Any = None,
    payload: Any = None,
    stored_result_type: Any = None,
    input_type: Any = None,
    has_output_data_type: bool | None = None,
) -> DeclaredResultType:
    """Read-time resolution of a stored result row's declared type (task 3.13).

    The single read adapter for **historical rows and results** — used by the
    session, output and repository read serialisations. Resolution order:

    1. a recorded ``result_type`` fact on the row (written by the envelope
       persistence path) wins;
    2. an envelope-shaped payload contributes its own ``result_type``;
    3. a legacy runtime outcome payload is normalised through
       :func:`normalize_result_envelope` (the ``__output_type`` /
       ``output_type`` internal marker is respected; a bare
       ``{"result": ...}`` body is the legacy ``auto`` outcome);
    4. otherwise the agent configuration's stored value resolves through
       :func:`normalize_declared_result_type` — ``auto`` reads as ``text``
       for task agents and ``markdown`` for conversational agents.

    Pure and deterministic. **Never writes back** and never revalidates
    history: the caller renders the stored payload unchanged and only the
    declared type is derived.
    """
    recorded_declared = _normalize_recorded_value(recorded)
    if recorded_declared is not None:
        return recorded_declared

    if isinstance(payload, Mapping):
        if is_envelope_shaped(payload):
            payload_declared = _normalize_recorded_value(payload.get("result_type"))
            if payload_declared is not None:
                return payload_declared
        else:
            # Legacy runtime outcome (the same marker keys
            # :func:`normalize_result_envelope` strips): the declared type
            # resolves from the marker; the payload itself is NOT rewritten.
            for marker_key in ("__output_type", "output_type", "result_type"):
                marker = payload.get(marker_key)
                if marker is None:
                    continue
                return normalize_declared_result_type(marker, input_type)
            try:
                # Single legacy read path for exotic legacy shapes — declared
                # type only, never a rewritten payload.
                return normalize_result_envelope(payload).result_type
            except Exception:
                pass

    return normalize_declared_result_type(
        stored_result_type,
        input_type,
        has_output_data_type=has_output_data_type,
    )


def _normalize_recorded_value(raw: Any) -> DeclaredResultType | None:
    """Normalise a recorded result-type fact, or return ``None``."""
    value = _value(raw)
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == LEGACY_AUTO:
        # ``auto`` is never a recorded producer value; treat it as absent so
        # the payload/adapter resolution below applies.
        return None
    try:
        return DeclaredResultType(text)
    except ValueError:
        if text in LEGACY_TEXT_RESULT_TYPES:
            # Legacy vocabulary rows read as text under the simplified words.
            return DeclaredResultType.text
        return None


def result_contract_mismatches(
    result: Any,
    declared_type: Any,
    *,
    required_keys: Sequence[str] | None = None,
) -> list[str]:
    """Return the human-readable mismatches of a result against its contract.

    The step/final-result contract check used by the fully-scripted dispatch
    path (Phase 3.5): the declared type drives the shape rule — a ``typed``
    result must be a JSON object carrying every required key, ``text``
    results must be strings. An empty list means the result satisfies the
    contract.

    This is a runtime **advisory** check for the script path only: a mismatch
    is an enumerated fallback trigger, never a run failure, and the binding
    verdict on scriptability remains Control Center plan validation.
    """
    declared = normalize_declared_result_type(declared_type)

    # The documented script return shape is ``{'result': <value>}`` — unwrap
    # it before comparing so a text contract is satisfied by the standard
    # script return (a bare dict with the business value inside ``result``).
    # Telemetry keys never appear here (the runner pops them first).
    unwrapped = result
    if (
        isinstance(unwrapped, dict)
        and set(unwrapped.keys()) == {"result"}
        and "result" in unwrapped
    ):
        unwrapped = unwrapped["result"]

    problems: list[str] = []
    if declared is DeclaredResultType.typed:
        if not isinstance(unwrapped, dict):
            problems.append(
                f"expected a JSON object for the '{declared.value}' contract, "
                f"got {type(unwrapped).__name__}"
            )
            return problems
        for key in required_keys or []:
            if key not in unwrapped:
                problems.append(f"missing required output field '{key}'")
        return problems
    # text → string
    if not isinstance(unwrapped, str):
        problems.append(
            f"expected a string for the '{declared.value}' contract, "
            f"got {type(unwrapped).__name__}"
        )
    return problems


# ── read-path projection for agent types (list/detail/management) ────────────


@dataclass(frozen=True)
class AgentContractView:
    """Normalised contract read projection for one agent type.

    Serialised into :class:`app.schemas.agents.AgentTypeRead` and the
    management-panel serialisation so both surfaces state the declared result
    type and both contracts without extra calls.
    """

    declared_result_type: DeclaredResultType
    stored_result_type: str | None
    conversational: bool
    input_data_type: DataTypeReference
    output_data_type: DataTypeReference
    legacy: bool
    legacy_reasons: tuple[str, ...]
    legacy_auto: bool
    typed_without_data_type: bool
    legacy_input_schema: bool
    legacy_output_schema: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "declared_result_type": self.declared_result_type.value,
            "stored_result_type": self.stored_result_type,
            "is_conversational": self.conversational,
            "input_data_type": self.input_data_type.as_dict(),
            "output_data_type": self.output_data_type.as_dict(),
            "legacy": self.legacy,
            "legacy_reasons": list(self.legacy_reasons),
            "legacy_auto": self.legacy_auto,
            "typed_without_data_type": self.typed_without_data_type,
            "legacy_input_schema": self.legacy_input_schema,
            "legacy_output_schema": self.legacy_output_schema,
        }


def describe_agent_contract(
    *,
    stored_result_type: Any = None,
    input_type: Any = None,
    input_schema: Any = None,
    output_schema: Any = None,
    input_data_type: Any = None,
    output_data_type: Any = None,
) -> AgentContractView:
    """Build the normalised read projection for an agent type (pure)."""
    legacy = normalize_legacy_contract(
        stored_result_type=stored_result_type,
        input_type=input_type,
        input_schema=input_schema,
        output_schema=output_schema,
        input_data_type_id=_get(input_data_type, "id") if input_data_type else None,
        output_data_type_id=_get(output_data_type, "id") if output_data_type else None,
    )
    return AgentContractView(
        declared_result_type=legacy.declared_result_type,
        stored_result_type=legacy.stored_result_type,
        conversational=is_conversational_input_type(input_type),
        input_data_type=_data_type_identity(input_data_type),
        output_data_type=_data_type_identity(output_data_type),
        legacy=legacy.legacy,
        legacy_reasons=legacy.legacy_reasons,
        legacy_auto=legacy.legacy_auto,
        typed_without_data_type=legacy.typed_without_data_type,
        legacy_input_schema=legacy.legacy_input_schema,
        legacy_output_schema=legacy.legacy_output_schema,
    )


# ── result envelope: build / normalise / validate ────────────────────────────


class EnvelopeValidationError(ValueError):
    """Raised when an envelope is structurally invalid.

    ``problems`` carries field-level messages (envelope field → problem).
    """

    def __init__(self, problems: Sequence[tuple[str, str]] | Sequence[ContractProblem]) -> None:
        self.problems: list[tuple[str, str]] = []
        for problem in problems:
            if isinstance(problem, ContractProblem):
                self.problems.append((problem.field, problem.message))
            else:
                self.problems.append((str(problem[0]), str(problem[1])))
        message = "; ".join(f"{field}: {msg}" for field, msg in self.problems)
        super().__init__(message or "Invalid result envelope")

    def as_dict(self) -> dict[str, Any]:
        return {
            "error": "invalid_envelope",
            "problems": [{"field": f, "message": m} for f, m in self.problems],
        }


_ENVELOPE_TOP_LEVEL_KEYS = frozenset(
    {
        "envelope_version",
        "status",
        "result_type",
        "result",
        "validation_status",
        "contract",
        "error",
        "producer",
    }
)

#: Keys used by the pre-change runtime outcome shapes. They are internal
#: bookkeeping, never business fields, and are stripped by the normaliser.
_LEGACY_INTERNAL_KEYS = frozenset({"__output_type", "output_type", "output_data"})


def is_envelope_shaped(raw: Any) -> bool:
    """Whether ``raw`` looks like a serialised :class:`ResultEnvelope`.

    The single structural check used by every relay and read path (delegation
    tool, Communication Hub pass-through, Control Center persistence, read
    adapter). It inspects the envelope's own keys only — never payload
    semantics — so relays stay transport-only:

    * a mapping carrying ``envelope_version`` is an envelope;
    * otherwise ``result_type`` together with ``producer`` identifies an
      envelope written before the version marker existed.

    A legacy outcome (``{"result": ...}``, a bare payload, a string) is not
    envelope-shaped.
    """
    if not isinstance(raw, Mapping):
        return False
    if "envelope_version" in raw:
        return True
    return "result_type" in raw and "producer" in raw


def _snapshot_contract(snapshot: ContractSnapshot | None) -> dict[str, Any]:
    if snapshot is None:
        return {"source": ContractSource.none.value}
    contract = snapshot.output_contract
    enforced = contract.enforced and contract.data_type_id is not None
    return {
        "source": contract.source.value,
        # Identity is only attached to the envelope when the contract actually
        # applies; a legacy attached data type stays in the snapshot but is not
        # presented as an enforced envelope contract.
        "data_type_id": contract.data_type_id if enforced else None,
        "data_type_slug": contract.data_type_slug if enforced else None,
        "data_type_name": contract.data_type_name if enforced else None,
        "schema_version": contract.schema_version if enforced else None,
    }


def _coerce_result_payload(result: Any, result_type: DeclaredResultType) -> Any:
    """Normalise the business result to the shape its declared type requires."""
    if result is None:
        return None
    if result_type is DeclaredResultType.typed:
        if isinstance(result, (dict, list)):
            return result
        if isinstance(result, str):
            try:
                return json.loads(result)
            except ValueError:
                return {"value": result}
        return {"value": result}
    # text → string
    if isinstance(result, str):
        return result
    return json.dumps(result, default=str)


def build_result_envelope(
    *,
    status: Any,
    result_type: Any,
    result: Any = None,
    validation_status: Any = None,
    contract: Any = None,
    error: Any = None,
    producer: Any = None,
    snapshot: ContractSnapshot | None = None,
    envelope_version: str = ENVELOPE_VERSION,
) -> "ResultEnvelope":
    """Normalise a path outcome plus contract into the canonical envelope.

    The returned object is a validated
    :class:`app.schemas.result_envelope.ResultEnvelope`.
    """
    declared = normalize_declared_result_type(result_type)
    contract_payload = dict(_snapshot_contract(snapshot))
    if isinstance(contract, Mapping):
        contract_payload.update({k: v for k, v in contract.items() if v is not None})
    elif contract is not None:
        contract_payload.update(contract.model_dump(exclude_none=True))

    if validation_status is None:
        has_contract = bool(contract_payload.get("data_type_id"))
        validation_status = (
            "valid"
            if declared is DeclaredResultType.typed and has_contract
            else "not_applicable"
        )

    envelope_payload = {
        "envelope_version": envelope_version,
        "status": status,
        "result_type": declared.value,
        "result": _coerce_result_payload(result, declared),
        "validation_status": validation_status,
        "contract": contract_payload,
        "error": error,
        "producer": producer,
    }
    return validate_envelope(envelope_payload)


def normalize_result_envelope(
    raw: Any,
    *,
    snapshot: ContractSnapshot | None = None,
    producer: Any = None,
    status: Any = None,
) -> "ResultEnvelope":
    """Normalise an already-shaped or legacy outcome into the canonical envelope.

    Accepts:

    * a :class:`ResultEnvelope` (validated and returned);
    * an envelope-shaped dict (``envelope_version`` present);
    * a legacy outcome dict such as ``{"result": ..., "__output_type": "…"}``
      or ``{"output_type": "…", "output_data": …}``;
    * a bare business payload (wrapped as the envelope's ``result``).
    """
    from app.schemas import result_envelope as envelope_models

    if isinstance(raw, envelope_models.ResultEnvelope):
        return validate_envelope(raw)

    if not isinstance(raw, Mapping):
        return build_result_envelope(
            status=status or "completed",
            result_type=(
                snapshot.declared_result_type if snapshot else DeclaredResultType.text
            ),
            result=raw,
            snapshot=snapshot,
            producer=producer,
        )

    data = dict(raw)
    if "envelope_version" in data:
        return validate_envelope(data)

    declared_raw = (
        data.pop("__output_type", None)
        or data.get("result_type")
        or data.get("output_type")
    )
    if declared_raw is None and snapshot is not None:
        declared_raw = snapshot.declared_result_type
    declared = normalize_declared_result_type(declared_raw)

    result = None
    for key in ("result", "output_data"):
        if key in data:
            result = data.pop(key)
            break
    if result is None:
        # Bare payload: every non-internal key is business data.
        result = data
    # Remaining internal bookkeeping is not business payload.
    business_payload = {
        key: value
        for key, value in result.items()
        if key not in _LEGACY_INTERNAL_KEYS
    } if isinstance(result, Mapping) else result

    return build_result_envelope(
        status=status or data.get("status") or "completed",
        result_type=declared,
        result=business_payload,
        validation_status=data.get("validation_status"),
        contract=data.get("contract"),
        error=data.get("error"),
        producer=producer or data.get("producer"),
        snapshot=snapshot,
    )


def validate_envelope(envelope: Any) -> "ResultEnvelope":
    """Validate an envelope (model or dict), raising field-specific problems."""
    from pydantic import ValidationError

    from app.schemas import result_envelope as envelope_models

    try:
        if isinstance(envelope, envelope_models.ResultEnvelope):
            # Re-validate to run the model-level invariant checks.
            return envelope_models.ResultEnvelope.model_validate(
                envelope.model_dump()
            )
        return envelope_models.ResultEnvelope.model_validate(envelope)
    except ValidationError as exc:
        problems: list[tuple[str, str]] = []
        for error in exc.errors():
            location = error.get("loc", ())
            message = str(error.get("msg", "invalid value"))
            if not location:
                # Model-level invariant failure: the validator joins every
                # field-specific problem as "field: message; field: message".
                if message.startswith("Value error, "):
                    message = message[len("Value error, ") :]
                for part in message.split("; "):
                    field, _, detail = part.partition(": ")
                    problems.append((field or "envelope", detail or part))
                continue
            field = ".".join(str(item) for item in location)
            problems.append((field, message))
        raise EnvelopeValidationError(problems) from exc
