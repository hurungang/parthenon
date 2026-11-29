"""unified agent io contract — backfill

Revision ID: 049a7cbb10a8
Revises: fda207236c60
Create Date: 2026-11-21 19:32:22.398194

Data-only revision that makes every pre-change row readable through the new
contract fields. Idempotent: it only touches rows that have not been backfilled
yet, so a second run changes nothing.

What it does
------------
1. For every ``agent_data_types`` row with ``schema IS NULL`` (all legacy
   rows), derive a canonical JSON Schema from the guided ``fields`` list:

       {"type": "object",
        "properties": {<name>: {"type": ..., "description": ..., "enum": [...],
                                "format": "date", "default": ...}},
        "required": [<names in field order>]}

   Field order, names, primitive types, enum allowed values, required flags,
   field descriptions and non-null defaults are preserved. The derived dialect
   is marked by leaving ``schema_version`` at 1 (the column default).
   Anything outside the supported subset (unknown field type, malformed entry,
   duplicate name) produces the best permissive object schema available and
   sets ``is_guided_representable = false`` instead of failing the migration —
   the definition is never silently truncated.
2. Sets ``schema_version = 1`` where NULL (defensive; the column is NOT NULL
   with default 1, so there should be none).
3. Sets ``agent_outputs.result_type = 'typed'`` where ``data_type_id`` is not
   null and ``result_type`` is still NULL — every existing typed record is a
   typed result.

Deliberately not changed
------------------------
* ``agent_types.output_type`` — legacy ``auto`` stays stored and is normalised
  by the read adapter. New configurations choose an explicit value.
* ``agent_jobs.output_data`` / ``agent_jobs.result_type`` — historical session
  payloads and envelopes stay untouched; ``result_type`` stays NULL so the read
  path applies the legacy normalisation (a historical ``auto`` agent reads as
  ``text``).
* No child references are created: none can exist before cutover, and the
  projection is built only by new saves.

Reversibility
-------------
``downgrade()`` recomputes the same deterministic derivation and clears
``schema`` only for rows that still match the backfilled document — definitions
authored after cutover (which differ from the derivation) are preserved instead
of being destroyed. ``schema_version`` / ``is_guided_representable`` keep their
column defaults (1 / true), which is exactly the state a structure downgrade
expects. ``agent_outputs.result_type`` is intentionally left in place: an
``AgentOutput`` row is a typed record by definition, so the value carries no
information that cannot be re-derived, and the structure revision's downgrade
drops the column. Other non-reversible nuance: enum labels added by the
structure revision cannot be withdrawn (PostgreSQL limitation, unused and
harmless).
"""
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '049a7cbb10a8'
down_revision: str | None = 'fda207236c60'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# JSON Schema fragments for the guided primitive field types.
_SCALAR_SCHEMA: dict[str, dict] = {
    'string': {'type': 'string'},
    'number': {'type': 'number'},
    'boolean': {'type': 'boolean'},
    'date': {'type': 'string', 'format': 'date'},
}


def _enum_plain_values(enum_values: object) -> list[str]:
    """Allowed values from either legacy shape (bare str or {value, ...})."""
    if not isinstance(enum_values, list):
        return []
    values: list[str] = []
    for entry in enum_values:
        if isinstance(entry, str):
            values.append(entry)
        elif isinstance(entry, dict) and entry.get('value') is not None:
            values.append(str(entry['value']))
    return values


def _derive_schema(fields: object) -> tuple[dict, bool]:
    """Derive ``(schema, is_guided_representable)`` from a legacy field list.

    Deterministic and total: never raises on malformed legacy data. A field the
    guided subset cannot express flags the whole definition as not
    representable; the field name is still present in ``properties`` so nothing
    is silently truncated.
    """
    schema: dict = {'type': 'object', 'properties': {}, 'required': []}
    if not isinstance(fields, list) or not fields:
        return schema, False

    representable = True
    properties: dict = {}
    required: list[str] = []

    for field in fields:
        if not isinstance(field, dict):
            representable = False
            continue

        name = field.get('name')
        if not isinstance(name, str) or not name.strip():
            representable = False
            continue

        field_type = field.get('type')
        if field_type in _SCALAR_SCHEMA:
            prop = dict(_SCALAR_SCHEMA[field_type])
        elif field_type == 'enum':
            values = _enum_plain_values(field.get('enum_values'))
            if values:
                prop = {'type': 'string', 'enum': values}
            else:
                # An enum with no allowed values cannot be expressed; keep the
                # field so the definition is not truncated.
                representable = False
                prop = {'type': 'string'}
        else:
            representable = False
            prop = {}

        description = field.get('description')
        if isinstance(description, str) and description:
            prop['description'] = description
        if field.get('default') is not None:
            prop['default'] = field['default']

        if name in properties:
            # Duplicate names are not expressible as an object schema.
            representable = False
        properties[name] = prop

        if field.get('required') is True:
            required.append(name)

    schema['properties'] = properties
    schema['required'] = required
    return schema, representable


def _as_dict(value: object) -> object:
    """Decode a JSON column that some drivers hand back as raw text."""
    if value is None or isinstance(value, (list, dict)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def upgrade() -> None:
    bind = op.get_bind()

    # ── 1. Canonical definition for every legacy data type ──────────────────
    rows = bind.execute(
        sa.text(
            'SELECT id, fields FROM agent_data_types WHERE "schema" IS NULL'
        )
    ).fetchall()

    for row in rows:
        schema, representable = _derive_schema(_as_dict(row.fields))
        bind.execute(
            sa.text(
                'UPDATE agent_data_types '
                'SET "schema" = CAST(:schema AS json), '
                '    is_guided_representable = :representable '
                'WHERE id = :id AND "schema" IS NULL'
            ),
            {
                'schema': json.dumps(schema, ensure_ascii=False),
                'representable': representable,
                'id': row.id,
            },
        )

    # ── 2. Definition dialect marker (defensive; default is already 1) ───────
    bind.execute(
        sa.text(
            'UPDATE agent_data_types SET schema_version = 1 '
            'WHERE schema_version IS NULL'
        )
    )

    # ── 3. Existing typed output records are typed results ──────────────────
    bind.execute(
        sa.text(
            "UPDATE agent_outputs SET result_type = 'typed' "
            'WHERE data_type_id IS NOT NULL AND result_type IS NULL'
        )
    )


def downgrade() -> None:
    """Clear only the definitions this revision derived.

    Rows whose canonical definition no longer matches the deterministic
    derivation (i.e. authored/edited after cutover) are preserved — downgrading
    must never destroy operator work.
    """
    bind = op.get_bind()

    rows = bind.execute(
        sa.text(
            'SELECT id, "schema", fields FROM agent_data_types '
            'WHERE "schema" IS NOT NULL'
        )
    ).fetchall()

    for row in rows:
        stored = _as_dict(row.schema)
        derived, _ = _derive_schema(_as_dict(row.fields))
        if stored == derived:
            bind.execute(
                sa.text(
                    'UPDATE agent_data_types SET "schema" = NULL WHERE id = :id'
                ),
                {'id': row.id},
            )

    # agent_outputs.result_type is left in place on purpose (see module
    # docstring): the value is re-derivable and the structure revision's
    # downgrade removes the column.
