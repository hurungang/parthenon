"""repair wiped data type definitions (unified-agent-io-contract)

Revision ID: d7e8f9a0b1c2
Revises: b8d3f1a2c4e6
Create Date: 2026-11-26

Data-only repair. The ``b8d3f1a2c4e6`` schema-cleanup pass contained a broken
inline ``_strip`` that recursed into ``properties`` treating each property NAME
as a schema keyword — every field name was dropped, leaving
``"properties": {}`` and an empty ``fields`` projection on 17 of 18 data type
rows. The strip function in that file is now fixed (properties special-case);
this revision restores the destroyed definitions:

* the six ``*-input`` data types created from legacy agent input schemas are
  restored VERBATIM from the original schemas (they were captured verbatim
  before the wipe; unsupported keywords such as ``pattern`` / ``minimum`` are
  stripped per the simplified-vocabulary decision, ``integer`` maps to
  ``number``), with the guided ``fields`` projection derived from the restored
  schema;
* the four airline output data types are reconstructed from recorded
  ``agent_outputs.field_values`` samples and the pre-wipe field inventory
  (field names, types and enum values; descriptions are NOT recoverable and
  are left empty for the operator to fill in);
* ``severity-level`` is reconstructed from recorded decision executions
  (observed input values: ``gold``, ``silver``).

Six rows are NOT recoverable and are left untouched (empty), for the operator
to re-enter: ``incident-report``, ``incident-severity-output``,
``severity-decision-making``, ``project-output``, ``e2e-round2-loan-mutwp55i``,
``e2e-round2-loan-mutwvbif``.

Idempotent: only rows whose ``fields`` projection is empty are repaired.
Downgrade: no-op — the pre-wipe definitions no longer exist anywhere, so there
is nothing to restore.
"""
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7e8f9a0b1c2"
down_revision: str | None = "b8d3f1a2c4e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Original legacy input schemas, captured verbatim before the wipe.
_INPUT_ORIGINALS: dict[str, dict] = {
    "airline-checkin-agent-input": {
        "type": "object",
        "properties": {
            "pnr": {"type": "string", "description": "Passenger's booking reference (PNR) — the code from their booking confirmation; speak of it as 'your booking reference', not a bare 'PNR'"},
            "lastName": {"type": "string", "description": "Passenger's last name (surname), used to verify identity against the booking"},
        },
        "required": ["pnr", "lastName"],
    },
    "airline-booking-lookup-agent-input": {
        "type": "object",
        "properties": {
            "pnr": {"type": "string", "description": "Passenger's booking reference (PNR) — the code from their booking confirmation; speak of it as 'your booking reference', not a bare 'PNR'"},
            "lastName": {"type": "string", "description": "Passenger's last name, used to verify identity against the booking"},
        },
        "required": ["pnr", "lastName"],
    },
    "supabase-project-query-agent-input": {
        "type": "object",
        "properties": {"project-id": {"type": "string", "description": "Project ID"}},
        "required": ["project-id"],
    },
    "flight-search-agent-input": {
        "type": "object",
        "properties": {
            "origin": {"type": "string", "description": "3-letter IATA origin airport code (e.g. JFK)", "pattern": "^[A-Za-z]{3}$"},
            "destination": {"type": "string", "description": "3-letter IATA destination airport code (e.g. LHR)", "pattern": "^[A-Za-z]{3}$"},
            "travel_date": {"type": "string", "format": "date", "description": "Travel date in YYYY-MM-DD"},
            "passengers": {"type": "integer", "minimum": 1, "description": "Optional passenger count"},
        },
        "required": ["origin", "destination", "travel_date"],
    },
    "airline-booking-agent-input": {
        "type": "object",
        "properties": {
            "departure_date": {"description": "Travel date (YYYY-MM-DD)", "type": "string"},
            "destination": {"description": "Arrival airport code (3-letter IATA, e.g. LHR) — not a city name", "type": "string"},
            "flight_number": {"description": "The flight number the passenger has chosen to book. OMIT this field on the first call to receive the flight options to present.", "type": "string"},
            "origin": {"description": "Departure airport code (3-letter IATA, e.g. JFK) — not a city name", "type": "string"},
            "passengers": {"description": "Passenger list with each passenger's type, e.g. 'John Doe (adult), Mary Doe (child)'", "type": "string"},
        },
        "required": ["origin", "destination", "departure_date", "passengers"],
    },
    "airline-quick-booking-agent-input": {
        "type": "object",
        "properties": {
            "origin": {"type": "string", "description": "Departure airport code (3-letter IATA, e.g. JFK) — not a city name"},
            "destination": {"type": "string", "description": "Arrival airport code (3-letter IATA, e.g. LHR) — not a city name"},
            "departure_date": {"type": "string", "description": "Travel date (YYYY-MM-DD)"},
            "passengers": {"type": "string", "description": "Passenger list with each passenger's full name and type, e.g. 'John Doe (adult), Mary Doe (child)'"},
        },
        "required": ["origin", "destination", "departure_date", "passengers"],
    },
}

_UNSTRIPPED_KEYS = {"pattern", "minimum", "maximum", "minLength", "maxLength", "multipleOf", "uniqueItems"}


def _strip_schema(schema: dict) -> dict:
    """Strip unsupported validation keywords (keeps properties structure)."""
    out: dict = {}
    for key, value in schema.items():
        if key in _UNSTRIPPED_KEYS:
            continue
        if key == "type" and value == "integer":
            out[key] = "number"
            continue
        if key in ("enum", "default"):
            out[key] = value
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {name: _strip_schema(prop) for name, prop in value.items()}
            continue
        if key == "items" and isinstance(value, dict):
            out[key] = _strip_schema(value)
            continue
        out[key] = value
    return out


def _derive_fields(schema: dict) -> list[dict]:
    """Derive the guided projection from a canonical schema."""
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    fields: list[dict] = []
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            continue
        ptype = prop.get("type")
        is_list = ptype == "array"
        source = prop.get("items") if is_list and isinstance(prop.get("items"), dict) else prop
        source_type = source.get("type")
        if source_type == "integer":
            source_type = "number"
        if source_type == "string" and source.get("format") == "date":
            guided = "date"
        elif isinstance(source.get("enum"), list):
            guided = "enum"
        elif source.get("x-parthenon-multiline") is True:
            guided = "text"
        else:
            guided = source_type or "string"
        entry: dict = {
            "name": name,
            "description": source.get("description") or "",
            "type": guided,
            "required": name in required,
            "is_list": is_list,
            "child_data_type_id": None,
            "child_data_type_slug": None,
        }
        if guided == "enum":
            entry["enum_values"] = [str(v) for v in (source.get("enum") or [])]
        default = source.get("default")
        if default is not None:
            entry["default"] = default
        fields.append(entry)
    return fields


def _schema_of(fields: list[dict]) -> dict:
    """Canonical object schema from a guided projection."""
    properties: dict = {}
    required: list[str] = []
    for field in fields:
        prop: dict = {"type": "string"}
        if field["type"] == "enum":
            prop["enum"] = list(field.get("enum_values") or [])
        if field["type"] == "date":
            prop["format"] = "date"
        if field.get("description"):
            prop["description"] = field["description"]
        if field.get("default") is not None:
            prop["default"] = field["default"]
        if field.get("is_list"):
            properties[field["name"]] = {"type": "array", "items": prop}
        else:
            properties[field["name"]] = prop
        if field.get("required"):
            required.append(field["name"])
    schema: dict = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def _f(name: str, ftype: str, *, enum: list[str] | None = None, required: bool = False, description: str = "") -> dict:
    field: dict = {
        "name": name,
        "description": description,
        "type": ftype,
        "enum_values": enum,
        "required": required,
        "is_list": False,
        "child_data_type_id": None,
        "child_data_type_slug": None,
    }
    return field


# Best-effort reconstructions from recorded agent_outputs.field_values samples.
_RECONSTRUCTED: dict[str, list[dict]] = {
    "airline-new-booking-output": [
        _f("message", "string", required=True),
        _f("status", "enum", enum=["booked", "paid"], required=True),
        _f("pnr", "string"),
        _f("flight_number", "string"),
        _f("origin", "string"),
        _f("destination", "string"),
        _f("departure", "string"),
        _f("passenger_count", "number"),
        _f("amount_due", "number"),
        _f("payment_link", "string"),
    ],
    "airline-booking-search-output": [
        _f("message", "string", required=True),
        _f("status", "enum", enum=["options_presented", "no_flights", "booked", "paid"], required=True),
        _f("flights", "string"),
        _f("pnr", "string"),
        _f("flight_number", "string"),
        _f("origin", "string"),
        _f("destination", "string"),
        _f("departure", "string"),
        _f("passenger_count", "number"),
        _f("amount_due", "number"),
        _f("payment_link", "string"),
    ],
    "airline-booking-lookup-output": [
        _f("pnr", "string", required=True),
        _f("status", "enum", enum=["booked", "paid", "checked-in", "cancelled"], required=True),
        _f("flight_number", "string"),
        _f("origin", "string"),
        _f("destination", "string"),
        _f("departure", "string"),
        _f("passenger_count", "number"),
        _f("passenger_seats", "string"),
    ],
    "airline-checkin-output": [
        _f("pnr", "string", required=True),
        _f("status", "enum", enum=["checked-in"], required=True),
        _f("identity_verified", "boolean"),
        _f("passengers_checked_in", "number"),
        _f("passenger_seats", "string"),
        _f("message", "string"),
    ],
    "severity-level": [
        # Observed in decision_execution_results.input_state_snapshot.
        _f("tier", "enum", enum=["gold", "silver"], required=True),
    ],
}

_REPAIR_NOTE = " (fields restored by d7e8f9a0b1c2 after the b8d3f1a2c4e6 wipe"


def upgrade() -> None:
    conn = op.get_bind()

    repaired_inputs = 0
    repaired_reconstructed = 0

    rows = conn.execute(
        sa.text(
            "SELECT id, slug, schema, fields FROM agent_data_types "
            "WHERE COALESCE(jsonb_array_length(fields::jsonb), 0) = 0"
        )
    ).mappings().all()

    for row in rows:
        slug = row["slug"]

        if slug in _INPUT_ORIGINALS:
            schema = _strip_schema(_INPUT_ORIGINALS[slug])
            fields = _derive_fields(schema)
            conn.execute(
                sa.text(
                    "UPDATE agent_data_types SET schema = CAST(:s AS json), "
                    "fields = CAST(:f AS json), is_guided_representable = true "
                    "WHERE id = :i"
                ),
                {"s": json.dumps(schema), "f": json.dumps(fields), "i": row["id"]},
            )
            repaired_inputs += 1
            print(f"  restored input contract {slug}: {len(fields)} field(s)")
            continue

        if slug in _RECONSTRUCTED:
            fields = _RECONSTRUCTED[slug]
            schema = _schema_of(fields)
            conn.execute(
                sa.text(
                    "UPDATE agent_data_types SET schema = CAST(:s AS json), "
                    "fields = CAST(:f AS json), is_guided_representable = true, "
                    "description = COALESCE(description, '') || :note "
                    "WHERE id = :i"
                ),
                {
                    "s": json.dumps(schema),
                    "f": json.dumps(fields),
                    "note": _REPAIR_NOTE,
                    "i": row["id"],
                },
            )
            repaired_reconstructed += 1
            print(f"  reconstructed {slug}: {len(fields)} field(s) — verify against your records")

    print(
        f"repair: {repaired_inputs} input contract(s) restored verbatim, "
        f"{repaired_reconstructed} output definition(s) reconstructed from samples"
    )


def downgrade() -> None:
    # No-op: the pre-wipe definitions no longer exist anywhere (the wipe
    # destroyed the only copy), so there is nothing to restore.
    print("repair downgrade: no-op (pre-wipe definitions are not recoverable)")
