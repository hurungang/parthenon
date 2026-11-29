"""contract vocabulary simplification (unified-agent-io-contract, operator amendment)

Revision ID: b8d3f1a2c4e6
Revises: a7c2e9b4d1f8
Create Date: 2026-11-24 12:00:00.000000

Self-contained migration for the simplified contract vocabulary:

Structure
---------
* ``ALTER TYPE agent_input_type_enum ADD VALUE IF NOT EXISTS 'text'``
* ``agent_types.input_description`` TEXT nullable (required at the API layer
  when ``input_type = 'text'``)

Data normalisation
------------------
* ``agent_types.output_type`` IN ('auto','markdown','json') → ``text``
* ``output_type = 'typed'`` with a NULL ``output_data_type_id`` → ``text``
* Historical ``agent_jobs.result_type`` / ``agent_outputs.result_type`` rows
  are deliberately NOT rewritten — the read adapter maps the legacy values.

Legacy cleanup
--------------
* ``input_schema = NULL`` where it is superseded (``input_data_type_id`` set,
  or ``input_type`` in none/text/conversation)
* ``output_schema = NULL`` where it is superseded (``output_data_type_id``
  set, or ``output_type <> 'typed'``) — the "legacy read-only schema" note
  disappears for every migrated row.

Data-type schema cleanup
------------------------
* Every ``agent_data_types.schema`` is rewritten with the unsupported
  validation keywords stripped (``pattern``, ``minimum``, ``maximum``, …,
  anything outside the supported keyword set), ``integer`` → ``number``,
  then the guided ``fields`` projection is REGENERATED and
  ``is_guided_representable`` set to true (the source-only flag becomes
  unreachable for stored rows). Nested ``items`` are stripped too.

Reversibility
-------------
The column and structure parts downgrade normally. The data normalisation is
NOT reversible: stripped validation keywords cannot be restored, and legacy
result types cannot be distinguished from a deliberate ``text`` choice. The
information loss is cosmetic — those keywords were never enforced anywhere —
and legacy result values keep rendering correctly (text covers markdown).
Enum values are never withdrawn (PostgreSQL cannot remove enum values safely);
``'text'`` stays in ``agent_input_type_enum`` after a downgrade.
"""
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8d3f1a2c4e6"
down_revision: str | None = "a7c2e9b4d1f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Keywords kept on a property when stripping (mirrors the canonicalizer).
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
        "x-parthenon-data-type-id",
        "x-parthenon-data-type-slug",
        "x-parthenon-enum-values",
        "x-parthenon-multiline",
    }
)


def _strip(node):  # type: ignore[no-untyped-def]
    """Recursively strip unsupported keywords; map integer → number."""
    if isinstance(node, list):
        return [_strip(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        key_str = str(key)
        if key_str in ("enum", "default", "x-parthenon-enum-values"):
            # Leaf business data — never recurse.
            out[key_str] = value
            continue
        if key_str == "type" and value == "integer":
            out[key_str] = "number"
            continue
        if key_str == "properties" and isinstance(value, dict):
            # Property NAMES are field names, not keywords — keep every key,
            # stripping each property definition. (Recursing without this
            # special case erases every field: names like "pnr" are not in
            # the keyword whitelist and would be dropped.)
            out[key_str] = {
                prop_name: _strip(prop) for prop_name, prop in value.items()
            }
            continue
        if key_str in _SUPPORTED_KEYWORDS or key_str.startswith("x-parthenon-"):
            out[key_str] = _strip(value)
        # anything else is dropped (never enforced anywhere)
    return out


def _guided_type(prop):  # type: ignore[no-untyped-def]
    """Map one canonical property to a guided field type key."""
    ptype = prop.get("type")
    if ptype == "string":
        if prop.get("format") == "date":
            return "date"
        if isinstance(prop.get("enum"), list):
            return "enum"
        if prop.get("x-parthenon-multiline") is True:
            return "text"
        return "string"
    if ptype == "number":
        return "number"
    if ptype == "boolean":
        return "boolean"
    return "string"


def _derive_fields(schema):  # type: ignore[no-untyped-def]
    """Derive the guided fields projection from a stripped schema."""
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []
    required = set(schema.get("required") or [])
    fields = []
    for name, prop in properties.items():
        if not isinstance(prop, dict) or not isinstance(name, str):
            continue
        is_list = prop.get("type") == "array"
        source = prop.get("items") if is_list and isinstance(prop.get("items"), dict) else prop
        if not isinstance(source, dict):
            continue
        entry = {
            "name": name,
            "description": source.get("description") or prop.get("description") or "",
            "type": _guided_type(source),
            "required": name in required,
            "is_list": is_list,
        }
        default = source.get("default", prop.get("default"))
        if default is not None:
            entry["default"] = default
        if entry["type"] == "enum":
            raw_enum = source.get("enum") or []
            described = source.get("x-parthenon-enum-values")
            if isinstance(described, list) and described:
                entry["enum_values"] = [
                    {
                        "value": str(e.get("value")),
                        "description": e.get("description"),
                    }
                    for e in described
                    if isinstance(e, dict) and e.get("value") is not None
                ]
            else:
                entry["enum_values"] = [str(v) for v in raw_enum]
        fields.append(entry)
    return fields


def upgrade() -> None:
    conn = op.get_bind()

    # ── structure ─────────────────────────────────────────────────────────
    op.execute("ALTER TYPE agent_input_type_enum ADD VALUE IF NOT EXISTS 'text'")
    op.add_column(
        "agent_types",
        sa.Column("input_description", sa.Text(), nullable=True),
    )

    # ── agent_types data normalisation ────────────────────────────────────
    conn.execute(
        sa.text(
            "UPDATE agent_types SET output_type = 'text' "
            "WHERE output_type IN ('auto', 'markdown', 'json')"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE agent_types SET output_type = 'text' "
            "WHERE output_type = 'typed' AND output_data_type_id IS NULL"
        )
    )

    # ── legacy schema cleanup (superseded free-text schemas) ──────────────
    # The freshly added 'text' enum label cannot be referenced inside the
    # transaction that added it (PostgreSQL restriction), so the condition
    # covers it as "anything that is not a typed/conversation input".
    conn.execute(
        sa.text(
            "UPDATE agent_types SET input_schema = NULL "
            "WHERE input_data_type_id IS NOT NULL "
            "   OR input_type IN ('none', 'conversation') "
            "   OR (input_type <> 'typed' AND input_type <> 'conversation')"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE agent_types SET output_schema = NULL "
            "WHERE output_data_type_id IS NOT NULL OR output_type <> 'typed'"
        )
    )

    # ── data-type schema cleanup (strip + regenerate + representable) ─────
    rows = conn.execute(
        sa.text("SELECT id, schema FROM agent_data_types WHERE schema IS NOT NULL")
    ).fetchall()
    updated = 0
    for row_id, raw_schema in rows:
        schema = raw_schema
        if isinstance(schema, str):
            try:
                schema = json.loads(schema)
            except (TypeError, ValueError):
                continue
        if not isinstance(schema, dict):
            continue
        stripped = _strip(schema)
        fields = _derive_fields(stripped)
        conn.execute(
            sa.text(
                "UPDATE agent_data_types SET schema = CAST(:s AS json), "
                "fields = CAST(:f AS json), is_guided_representable = true "
                "WHERE id = :i"
            ),
            {
                "s": json.dumps(stripped),
                "f": json.dumps(fields),
                "i": str(row_id),
            },
        )
        updated += 1
    print(f"contract vocabulary simplification: {updated} data type schema(s) cleaned")


def downgrade() -> None:
    # Restore is NOT possible for the stripped keywords: they were never
    # enforced anywhere, so the loss is cosmetic — documented honestly here.
    # The legacy result-type values are likewise not restored (rows already
    # read as text and text covers markdown).
    op.drop_column("agent_types", "input_description")
    # NOTE: the 'text' enum value is NOT withdrawn — PostgreSQL cannot remove
    # enum values safely, and remaining rows may legitimately use it.
    print(
        "contract vocabulary simplification downgrade: structural parts only; "
        "stripped keywords and legacy result-type values are not restorable"
    )
