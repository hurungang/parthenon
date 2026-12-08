"""decision tool answer contract

Revision ID: d0e1f2a3b4c5
Revises: c6d7e8f9a0b1
Create Date: 2026-12-06

Decision tools declared an "output data type" that validated nothing: answers
are keyed by the tool's questions, and the only runtime use of the reference
was to generate questions when the author wrote none. This revision replaces
that inert reference with a persisted **answer contract** derived from the
questions, plus an input signature used to warn the author when the referenced
input data type drifted.

* ``contract`` — JSON document ``{version, fields:[{key,type,required,
  instructions?,options?|rubric?}]}``.
* ``input_signature`` — JSON snapshot of the input data type's fields.
* ``output_data_type_id`` — RETIRED as a configuration surface: kept for audit
  and legacy clients, never read by readiness/execution/description. Its FK
  becomes ``ON DELETE SET NULL`` so an inert reference no longer blocks data
  type deletion.

Backfill (idempotent — rows that already carry a contract are skipped):
manual questions → contract; else the legacy output data type's fields →
contract (preserves existing answer keys); input signature from the input type.
"""
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d0e1f2a3b4c5"
down_revision: str | None = "c6d7e8f9a0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_NAME = "decision_tools_output_data_type_id_fkey"
_CONTRACT_VERSION = 1
_DEFAULT_RUBRIC = [
    "1 - very poor",
    "2 - poor",
    "3 - adequate",
    "4 - good",
    "5 - excellent",
]


def _as_obj(value):
    """Decode a JSON column that may arrive as text or already-decoded."""
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _contract_from_questions(rows: list[dict]) -> dict:
    fields: list[dict] = []
    for row in rows:
        key = (row.get("question_key") or "").strip()
        if not key:
            continue
        qtype = str(row.get("question_type") or "choice")
        if qtype.startswith("DecisionQuestionType."):
            qtype = qtype.split(".", 1)[1]
        required = bool(row.get("is_required", True))
        instructions = row.get("instructions")
        criteria = _as_obj(row.get("criteria_options"))
        field: dict = {"key": key, "type": "choice", "required": required}
        if instructions:
            field["instructions"] = instructions
        if qtype == "score":
            field["type"] = "score"
            rubric = (
                [str(entry) for entry in criteria]
                if isinstance(criteria, list) and criteria
                else list(_DEFAULT_RUBRIC)
            )
            field["rubric"] = rubric
        elif qtype == "noul":
            field["type"] = "noul"
        else:
            options = []
            if isinstance(criteria, dict):
                for option_key, description in criteria.items():
                    if str(option_key).strip():
                        options.append(
                            {
                                "key": str(option_key),
                                "description": str(description or option_key),
                            }
                        )
            if options:
                field["options"] = options
        fields.append(field)
    return {"version": _CONTRACT_VERSION, "fields": fields}


def _contract_from_fields(fields_value) -> dict:
    """Legacy seeding: mirror the historical output-type derivation."""
    fields = _as_obj(fields_value)
    contract_fields: list[dict] = []
    if not isinstance(fields, list):
        return {"version": _CONTRACT_VERSION, "fields": contract_fields}
    for entry in fields:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        name = str(entry["name"])
        field_type = str(entry.get("type") or "string").lower()
        required = bool(entry.get("required", True))
        description = (entry.get("description") or "").strip() or None
        field: dict = {"key": name, "type": "choice", "required": required}
        if description:
            field["instructions"] = description
        if field_type == "enum":
            options = []
            for value in entry.get("enum_values") or []:
                if isinstance(value, str):
                    options.append({"key": value, "description": value})
                elif isinstance(value, dict) and value.get("value") is not None:
                    option_key = str(value["value"])
                    options.append(
                        {
                            "key": option_key,
                            "description": str(
                                value.get("description") or option_key
                            ),
                        }
                    )
            if options:
                field["options"] = options
        elif field_type == "number":
            field["type"] = "score"
            field["rubric"] = list(_DEFAULT_RUBRIC)
        elif field_type == "boolean":
            field["type"] = "noul"
        contract_fields.append(field)
    return {"version": _CONTRACT_VERSION, "fields": contract_fields}


def _signature(fields_value) -> dict:
    fields = _as_obj(fields_value)
    signature: list[dict] = []
    if isinstance(fields, list):
        for entry in fields:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            item = {
                "name": str(entry["name"]),
                "type": str(entry.get("type") or "string").lower(),
                "is_list": bool(entry.get("is_list", False)),
            }
            if entry.get("child_data_type_id"):
                item["child_data_type_id"] = str(entry["child_data_type_id"])
            signature.append(item)
    return {"fields": signature}


def upgrade() -> None:
    op.add_column("decision_tools", sa.Column("contract", sa.JSON(), nullable=True))
    op.add_column(
        "decision_tools", sa.Column("input_signature", sa.JSON(), nullable=True)
    )

    conn = op.get_bind()

    # Retired reference: stop the FK from blocking data type deletion.
    op.drop_constraint(_FK_NAME, "decision_tools", type_="foreignkey")
    op.create_foreign_key(
        _FK_NAME,
        "decision_tools",
        "agent_data_types",
        ["output_data_type_id"],
        ["id"],
        ondelete="SET NULL",
    )

    tools = conn.execute(
        sa.text(
            "SELECT id, output_data_type_id, input_data_type_id, contract "
            "FROM decision_tools"
        )
    ).mappings().all()

    backfilled = 0
    for tool in tools:
        if _as_obj(tool["contract"]) is not None:
            continue

        question_rows = conn.execute(
            sa.text(
                "SELECT question_key, question_type, instructions, "
                "criteria_options, is_required FROM decision_tool_questions "
                "WHERE decision_tool_id = :tool_id ORDER BY ordering"
            ),
            {"tool_id": tool["id"]},
        ).mappings().all()

        if question_rows:
            contract = _contract_from_questions([dict(row) for row in question_rows])
        elif tool["output_data_type_id"] is not None:
            output_fields = conn.execute(
                sa.text("SELECT fields FROM agent_data_types WHERE id = :id"),
                {"id": tool["output_data_type_id"]},
            ).scalar_one_or_none()
            contract = _contract_from_fields(output_fields)
        else:
            contract = {"version": _CONTRACT_VERSION, "fields": []}

        input_fields = None
        if tool["input_data_type_id"] is not None:
            input_fields = conn.execute(
                sa.text("SELECT fields FROM agent_data_types WHERE id = :id"),
                {"id": tool["input_data_type_id"]},
            ).scalar_one_or_none()

        conn.execute(
            sa.text(
                "UPDATE decision_tools SET contract = CAST(:c AS json), "
                "input_signature = CAST(:s AS json) WHERE id = :id"
            ),
            {
                "c": json.dumps(contract),
                "s": json.dumps(_signature(input_fields)) if input_fields is not None else None,
                "id": tool["id"],
            },
        )
        backfilled += 1

    print(f"decision tool contract: backfilled {backfilled} row(s)")


def downgrade() -> None:
    op.drop_constraint(_FK_NAME, "decision_tools", type_="foreignkey")
    op.create_foreign_key(
        _FK_NAME,
        "decision_tools",
        "agent_data_types",
        ["output_data_type_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_column("decision_tools", "input_signature")
    op.drop_column("decision_tools", "contract")
