"""unified agent io contract — migrate legacy typed input schemas to data types

Revision ID: a7c2e9b4d1f8
Revises: 049a7cbb10a8
Create Date: 2026-11-24 10:20:00.000000

Data-only revision requested by the operator: for every agent type whose input
is still carried by the LEGACY free-text ``input_schema`` (``input_type =
'typed'`` with no ``input_data_type_id``), create a registry data type from
that schema and assign it as the agent type's input contract.

What it does
------------
For each convertible row:

1. Creates one ``agent_data_types`` row:
   * ``name``   = ``"<agent type name> Input"``
   * ``slug``   = ``"<agent type name>-input"`` (numeric suffix on collision)
   * ``tenant_id`` = the agent type's tenant (same tenant by construction)
   * ``schema`` = the legacy ``input_schema`` **verbatim** — the original
     document is the contract of record, so validation keywords such as
     ``pattern`` / ``minimum`` survive the conversion untouched
   * ``fields`` = the guided projection derived from the schema (primitive
     types, enum allowed values, required flags, descriptions, defaults,
     ``format: "date"`` → date, ``integer`` → number, primitive arrays →
     list flags)
   * ``is_guided_representable`` = false when the schema uses keywords the
     guided field model cannot express (``pattern``, ``minimum``, unknown
     formats, ...) — the definition stays fully enforced from ``schema`` and
     the guided editor shows it as source-only
   * ``description`` ends with the provenance marker
     ``(unified-agent-io-contract legacy input migration)`` used by the
     downgrade to identify exactly the rows this revision created
2. Sets ``agent_types.input_data_type_id`` to the new data type.

Deliberately skipped (left untouched, stay readable via the legacy adapter)
---------------------------------------------------------------------------
* ``input_type = 'none'`` rows whose ``input_schema`` is vestigial (never
  enforced for free-prompt agents)
* rows with a NULL / non-object / property-less schema
* schemas using constructs outside the data-type model (nested objects,
  one-of/any-of, non-string enum values, array-of-object) — per the change's
  "compatibility over purity" rule an unfaithful conversion is never attempted

Reversibility
-------------
``downgrade()`` first nulls ``agent_types.input_data_type_id`` for references
that point at a provenance-marked data type, then deletes exactly those data
types. Rows created or edited after the upgrade (different description, or a
reference moved elsewhere by an operator) are preserved.
"""
import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c2e9b4d1f8"
down_revision: str | None = "049a7cbb10a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVENANCE_MARKER = "(unified-agent-io-contract legacy input migration)"

_PROPERTY_KEYS = {"type", "description", "enum", "default", "format", "items"}
_ITEM_KEYS = {"type", "enum", "description", "format"}


def _derive_fields(schema: dict) -> tuple[list[dict], bool]:
    """Derive the guided projection from a legacy input schema.

    Returns ``(fields, fully_guided_representable)``. ``([], False)`` means the
    schema is outside the data-type model and must not be converted.
    """
    if not isinstance(schema, dict):
        return [], False
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return [], False
    required = set(schema.get("required") or [])
    fields: list[dict] = []
    representable = True

    for name, prop in properties.items():
        if not isinstance(prop, dict) or not isinstance(name, str) or not name.strip():
            return [], False

        ptype = prop.get("type")
        keys = set(prop.keys())
        is_list = False
        enum_values = None
        fmt = prop.get("format")
        item_default = None

        if ptype == "array":
            is_list = True
            items = prop.get("items")
            if not isinstance(items, dict) or not set(items.keys()) <= _ITEM_KEYS:
                return [], False
            ptype = items.get("type")
            enum_values = items.get("enum")
            fmt = items.get("format")
            item_default = items.get("default")
            if not set(prop.keys()) <= {"type", "description", "items", "default"}:
                representable = False
        elif not keys <= _PROPERTY_KEYS:
            representable = False

        if ptype == "integer":
            ptype = "number"
        if ptype not in ("string", "number", "boolean"):
            return [], False

        if ptype == "string" and fmt == "date":
            mapped = "date"
        elif isinstance(fmt, str) and fmt:
            representable = False
            mapped = "date" if fmt == "date" else ptype
        else:
            mapped = ptype

        if enum_values is None and prop.get("enum") is not None and not is_list:
            enum_values = prop.get("enum")
        if enum_values is not None:
            if (
                not isinstance(enum_values, list)
                or not enum_values
                or not all(isinstance(v, str) for v in enum_values)
            ):
                return [], False

        fields.append(
            {
                "name": name,
                "description": prop.get("description") or "",
                "type": mapped,
                "enum_values": enum_values,
                "required": name in required,
                "default": prop.get("default", item_default),
                "is_list": is_list,
                "child_data_type_id": None,
                "child_data_type_slug": None,
            }
        )

    if not fields:
        return [], False
    return fields, representable


def upgrade() -> None:
    conn = op.get_bind()
    agents = conn.execute(
        sa.text(
            "SELECT id, name, tenant_id, input_schema FROM agent_types "
            "WHERE input_type = 'typed' AND input_data_type_id IS NULL "
            "AND input_schema IS NOT NULL"
        )
    ).mappings().all()

    converted = 0
    for agent in agents:
        schema = agent["input_schema"]
        if isinstance(schema, str):
            try:
                schema = json.loads(schema)
            except (TypeError, ValueError):
                schema = None
        if not isinstance(schema, dict):
            continue
        fields, representable = _derive_fields(schema)
        if not fields:
            # Outside the data-type model (nested objects, non-string enums,
            # ...). Leave the legacy schema in place — the read adapter keeps
            # it working and the operator notes cover the manual path.
            print(
                f"  skip {agent['name']}: legacy input schema is outside the "
                "data-type model — left readable as legacy"
            )
            continue

        tenant_id = agent["tenant_id"]
        base_name = f"{agent['name']} Input"
        base_slug = f"{agent['name']}-input"
        name, slug = base_name, base_slug
        suffix = 2
        while True:
            exists = conn.execute(
                sa.text(
                    "SELECT count(*) FROM agent_data_types "
                    "WHERE tenant_id = :t AND (name = :n OR slug = :s)"
                ),
                {"t": tenant_id, "n": name, "s": slug},
            ).scalar()
            if not exists:
                break
            name = f"{base_name} {suffix}"
            slug = f"{base_slug}-{suffix}"
            suffix += 1

        description = (
            f"Input contract migrated from the legacy free-text input schema "
            f"of agent type '{agent['name']}' {_PROVENANCE_MARKER}."
        )
        new_id = uuid.uuid4()
        conn.execute(
            sa.text(
                "INSERT INTO agent_data_types "
                "(id, tenant_id, name, slug, description, fields, schema, "
                " schema_version, is_guided_representable, created_at, updated_at) "
                "VALUES (:id, :t, :n, :s, :d, CAST(:f AS json), CAST(:sc AS json), "
                " 1, :r, now(), now())"
            ),
            {
                "id": new_id,
                "t": tenant_id,
                "n": name,
                "s": slug,
                "d": description,
                "f": json.dumps(fields),
                "sc": json.dumps(schema),
                "r": representable,
            },
        )
        conn.execute(
            sa.text(
                "UPDATE agent_types SET input_data_type_id = :dt WHERE id = :a"
            ),
            {"dt": new_id, "a": agent["id"]},
        )
        converted += 1
        print(
            f"  converted {agent['name']} -> data type '{slug}' "
            f"(guided-representable={representable})"
        )

    print(f"legacy input migration: {converted} agent type(s) converted")


def downgrade() -> None:
    conn = op.get_bind()
    marker = f"%{_PROVENANCE_MARKER}%"

    # Null the references first (only where they still point at a migrated type).
    conn.execute(
        sa.text(
            "UPDATE agent_types a SET input_data_type_id = NULL "
            "WHERE a.input_data_type_id IN ("
            "  SELECT d.id FROM agent_data_types d WHERE d.description LIKE :m)"
        ),
        {"m": marker},
    )
    deleted = conn.execute(
        sa.text("DELETE FROM agent_data_types WHERE description LIKE :m"),
        {"m": marker},
    ).rowcount
    print(f"legacy input migration downgrade: {deleted} migrated data type(s) removed")
