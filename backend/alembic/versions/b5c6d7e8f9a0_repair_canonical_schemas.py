"""repair canonical schemas — number/boolean types dropped by the wipe repair

Revision ID: b5c6d7e8f9a0
Revises: a2b3c4d5e6f7
Create Date: 2026-11-29

Data-only repair. The ``d7e8f9a0b1c2`` reconstruction derived canonical
schemas with an incomplete type map (string/enum/date only) — ``number`` and
``boolean`` fields were silently written as ``{"type": "string"}``. The typed
-output validation then failed on every DeepSeek run ("amount_due must be a
number, got str") even though the model faithfully followed the schema it was
given.

This revision re-derives the canonical schema for every data type row DIRECTLY
from its ``fields`` projection using the complete type map (string / number /
boolean / date / enum, plus list markers and child-reference extensions),
preserving required flags, descriptions and defaults. Idempotent: rows whose
re-derived schema equals the stored one are skipped.

Reversibility: the previous canonical schema is not restorable (it was the
corrupt artifact this revision replaces); the ``fields`` projection remains
the durable source, so the pre-repair state can always be re-derived from
``fields`` if ever needed.
"""
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5c6d7e8f9a0"
down_revision: str | None = "a2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_PROP_TYPE_MAP = {
    "string": {"type": "string"},
    "text": {"type": "string", "x-parthenon-multiline": True},
    "number": {"type": "number"},
    "boolean": {"type": "boolean"},
    "date": {"type": "string", "format": "date"},
    "datetime": {"type": "string", "format": "date-time"},
}


def _derive_schema(fields: list) -> dict:
    properties: dict = {}
    required: list[str] = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or "").strip()
        if not name:
            continue
        ftype = field.get("type") or "string"
        prop: dict = {}
        is_list = bool(field.get("is_list"))
        child_id = field.get("child_data_type_id")
        child_slug = field.get("child_data_type_slug")

        if ftype == "enum":
            # Split described entries ({value, description}) into the
            # x-parthenon-enum-values extension — the schema ``enum`` array
            # itself carries plain values only.
            enum_values = field.get("enum_values") or []
            described = [
                v for v in enum_values if isinstance(v, dict) and v.get("value")
            ]
            plain = [v.get("value") if isinstance(v, dict) else v for v in enum_values]
            prop = {"type": "string", "enum": [str(v) for v in plain]}
            if described:
                prop["x-parthenon-enum-values"] = described
        elif ftype == "child":
            prop = {"type": "object"}
            if child_id:
                prop["x-parthenon-data-type-id"] = str(child_id)
            if child_slug:
                prop["x-parthenon-data-type-slug"] = str(child_slug)
        else:
            prop = dict(_PROP_TYPE_MAP.get(ftype, {"type": "string"}))

        if field.get("description"):
            prop["description"] = field["description"]
        if field.get("default") is not None:
            prop["default"] = field["default"]

        if is_list:
            # Field-level description describes the LIST property (consistent
            # with the canonicalizer), not the individual item schema.
            description = prop.pop("description", None) or field.get("description")
            array_prop: dict = {"type": "array", "items": prop}
            if description:
                array_prop["description"] = description
            properties[name] = array_prop
        else:
            properties[name] = prop
        if field.get("required"):
            required.append(name)

    schema: dict = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, fields, schema, schema_version FROM agent_data_types "
            "WHERE fields IS NOT NULL"
        )
    ).mappings().all()

    repaired = 0
    for row in rows:
        fields = row["fields"]
        if not isinstance(fields, list):
            continue
        derived = _derive_schema(fields)
        current = row["schema"]
        if isinstance(current, str):
            try:
                current = json.loads(current)
            except (TypeError, ValueError):
                current = None
        if current == derived:
            continue
        conn.execute(
            sa.text(
                "UPDATE agent_data_types SET schema = CAST(:s AS json), "
                "schema_version = 2 WHERE id = :i"
            ),
            {"s": json.dumps(derived), "i": str(row["id"])},
        )
        repaired += 1
    print(f"canonical schema repair: {repaired} data type(s) re-derived from fields")


def downgrade() -> None:
    # The pre-repair canonical schemas were corrupt (numeric/boolean fields
    # typed as strings) — nothing meaningful to restore. The fields projection
    # remains the durable source and can always re-derive them.
    print("downgrade: no-op (fields projection remains the durable source)")
