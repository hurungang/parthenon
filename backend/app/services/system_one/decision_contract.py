"""Decision tool output contract — the persisted answer shape.

A decision tool's answers are keyed by its questions (``question_key``), never
validated against a data type. The *contract* makes that shape explicit: it is
derived from the questions on every save and stored on the tool, so the
authoring preview, the generated description and execution all read the same
definition.

Legacy seeding: tools authored before the contract existed referenced an
"output data type" whose fields generated their questions. When such a tool has
no manual questions, the contract is derived from that type's fields so the
answer keys stay identical. The reference itself is retired — it is never read
by readiness, execution, description or usage maps.

Nothing here touches the database; helpers are pure and unit-testable.
"""
from __future__ import annotations

from typing import Any

from app.db.models.decision_tools import DecisionQuestionType, DecisionToolQuestion

#: Bumped only when the persisted contract document changes shape.
CONTRACT_VERSION = 1

#: Default rubric legend for score fields (mirrors the legacy derivation).
DEFAULT_SCORE_RUBRIC = [
    "1 - very poor",
    "2 - poor",
    "3 - adequate",
    "4 - good",
    "5 - excellent",
]


def _choice_options(criteria: Any) -> list[dict[str, str]]:
    """Normalise choice criteria (option key → description) into a list."""
    if not isinstance(criteria, dict):
        return []
    return [
        {"key": str(key), "description": str(description or key)}
        for key, description in criteria.items()
        if str(key).strip()
    ]


def _contract_field(
    *,
    key: str,
    field_type: str,
    required: bool,
    instructions: str | None = None,
    options: list[dict[str, str]] | None = None,
    rubric: list[str] | None = None,
) -> dict[str, Any]:
    field: dict[str, Any] = {
        "key": key,
        "type": field_type,
        "required": required,
    }
    if instructions:
        field["instructions"] = instructions
    if options:
        field["options"] = options
    if rubric:
        field["rubric"] = rubric
    return field


def build_contract_from_questions(
    questions: list[DecisionToolQuestion] | list[Any],
) -> dict[str, Any]:
    """Build the persisted contract from an ordered question set.

    Manual questions are the authoring source of truth, so the contract is
    their 1:1 projection: ``choice`` → options, ``score`` → rubric, ``noul`` →
    binary judgment.
    """
    fields: list[dict[str, Any]] = []
    for question in questions:
        key = str(getattr(question, "question_key", "") or "").strip()
        if not key:
            continue
        qtype = getattr(question, "question_type", DecisionQuestionType.choice)
        if not isinstance(qtype, DecisionQuestionType):
            try:
                qtype = DecisionQuestionType(str(qtype))
            except ValueError:
                qtype = DecisionQuestionType.choice
        criteria = getattr(question, "criteria_options", None)
        required = bool(getattr(question, "is_required", True))
        instructions = getattr(question, "instructions", None)
        if qtype == DecisionQuestionType.choice:
            fields.append(
                _contract_field(
                    key=key,
                    field_type="choice",
                    required=required,
                    instructions=instructions,
                    options=_choice_options(criteria),
                )
            )
        elif qtype == DecisionQuestionType.score:
            rubric = (
                [str(entry) for entry in criteria]
                if isinstance(criteria, list) and criteria
                else list(DEFAULT_SCORE_RUBRIC)
            )
            fields.append(
                _contract_field(
                    key=key,
                    field_type="score",
                    required=required,
                    instructions=instructions,
                    rubric=rubric,
                )
            )
        else:  # noul
            fields.append(
                _contract_field(
                    key=key,
                    field_type="noul",
                    required=required,
                    instructions=instructions,
                )
            )
    return {"version": CONTRACT_VERSION, "fields": fields}


def build_contract_from_fields(fields: Any) -> dict[str, Any]:
    """Legacy seeding: contract from an ``AgentDataType.fields`` projection.

    Reproduces the historical 1:1 derivation exactly (enum → choice with the
    verbatim options, number → score with the default rubric, boolean → noul,
    string/unknown → free-form choice) so pre-change tools keep the same answer
    keys and option sets.
    """
    contract_fields: list[dict[str, Any]] = []
    if not isinstance(fields, list):
        return {"version": CONTRACT_VERSION, "fields": contract_fields}
    for field in fields:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        name = str(field["name"])
        field_type = str(field.get("type", "string")).lower()
        description = (field.get("description") or "").strip() or None
        required = bool(field.get("required", True))
        if field_type == "enum":
            options: list[dict[str, str]] = []
            for entry in field.get("enum_values") or []:
                if isinstance(entry, str):
                    options.append({"key": entry, "description": entry})
                elif isinstance(entry, dict) and entry.get("value") is not None:
                    value = str(entry["value"])
                    options.append(
                        {
                            "key": value,
                            "description": str(entry.get("description") or value),
                        }
                    )
            contract_fields.append(
                _contract_field(
                    key=name,
                    field_type="choice",
                    required=required,
                    instructions=description,
                    options=options,
                )
            )
        elif field_type == "number":
            contract_fields.append(
                _contract_field(
                    key=name,
                    field_type="score",
                    required=required,
                    instructions=description,
                    rubric=list(DEFAULT_SCORE_RUBRIC),
                )
            )
        elif field_type == "boolean":
            contract_fields.append(
                _contract_field(
                    key=name,
                    field_type="noul",
                    required=required,
                    instructions=description,
                )
            )
        else:  # string (and unknown types) → free-form choice question
            contract_fields.append(
                _contract_field(
                    key=name,
                    field_type="choice",
                    required=required,
                    instructions=description,
                )
            )
    return {"version": CONTRACT_VERSION, "fields": contract_fields}


def contract_fields(contract: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return the contract's field list (empty for a missing/invalid document)."""
    if not isinstance(contract, dict):
        return []
    fields = contract.get("fields")
    return fields if isinstance(fields, list) else []


def questions_from_contract(
    contract: dict[str, Any] | None,
) -> list[DecisionToolQuestion]:
    """Build transient questions from the persisted contract.

    The instances are never persisted — execution and description need the
    same question protocol while the contract remains the stored source of
    truth.
    """
    questions: list[DecisionToolQuestion] = []
    for order, field in enumerate(contract_fields(contract)):
        key = field.get("key")
        if not key:
            continue
        raw_type = str(field.get("type") or "choice").lower()
        if raw_type == "score":
            question_type = DecisionQuestionType.score
            criteria: Any = [
                str(entry) for entry in (field.get("rubric") or [])
            ] or list(DEFAULT_SCORE_RUBRIC)
        elif raw_type == "noul":
            question_type = DecisionQuestionType.noul
            criteria = None
        else:
            question_type = DecisionQuestionType.choice
            options = field.get("options") or []
            criteria = {
                str(option.get("key")): str(
                    option.get("description") or option.get("key")
                )
                for option in options
                if isinstance(option, dict) and option.get("key")
            }
        questions.append(
            DecisionToolQuestion(
                ordering=order,
                question_key=str(key),
                question_type=question_type,
                instructions=field.get("instructions"),
                criteria_options=criteria,
                is_required=bool(field.get("required", True)),
            )
        )
    return questions


def input_signature(fields: Any) -> dict[str, Any]:
    """Snapshot the referenced input data type's fields for drift detection."""
    signature: list[dict[str, Any]] = []
    if not isinstance(fields, list):
        return {"fields": signature}
    for field in fields:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        entry: dict[str, Any] = {
            "name": str(field["name"]),
            "type": str(field.get("type") or "string").lower(),
            "is_list": bool(field.get("is_list", False)),
        }
        child = field.get("child_data_type_id")
        if child:
            entry["child_data_type_id"] = str(child)
        signature.append(entry)
    return {"fields": signature}


def diff_input_signature(
    stored: dict[str, Any] | None,
    current: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Compare a saved input signature with the current one.

    Returns ``None`` when nothing changed (or when no signature was captured —
    pre-migration rows are not nagged). Otherwise returns
    ``{"changed": True, "added": [...], "removed": [...], "type_changed": [...]}``
    where the entries are field names.
    """
    if not isinstance(stored, dict) or not isinstance(current, dict):
        return None
    stored_by_name = {
        str(field.get("name")): field
        for field in stored.get("fields") or []
        if isinstance(field, dict) and field.get("name")
    }
    current_by_name = {
        str(field.get("name")): field
        for field in current.get("fields") or []
        if isinstance(field, dict) and field.get("name")
    }
    added = sorted(set(current_by_name) - set(stored_by_name))
    removed = sorted(set(stored_by_name) - set(current_by_name))
    type_changed = sorted(
        name
        for name in set(stored_by_name) & set(current_by_name)
        if (
            stored_by_name[name].get("type") != current_by_name[name].get("type")
            or bool(stored_by_name[name].get("is_list"))
            != bool(current_by_name[name].get("is_list"))
            or str(stored_by_name[name].get("child_data_type_id") or "")
            != str(current_by_name[name].get("child_data_type_id") or "")
        )
    )
    if not (added or removed or type_changed):
        return None
    return {
        "changed": True,
        "added": added,
        "removed": removed,
        "type_changed": type_changed,
    }


__all__ = [
    "CONTRACT_VERSION",
    "DEFAULT_SCORE_RUBRIC",
    "build_contract_from_questions",
    "build_contract_from_fields",
    "contract_fields",
    "questions_from_contract",
    "input_signature",
    "diff_input_signature",
]
