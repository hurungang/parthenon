"""Unit tests for the MCP tool-call input validator (exact schema errors).

Covers the booking-tool failure shape that motivated the validator: the model
hallucinated ``fullname`` instead of the required ``name`` key and the tool's
generic runtime error ("Passenger name must not be empty") gave it nothing
actionable. The validator must produce path-qualified, correctable messages.
"""
import pytest

from app.services.validation.mcp_input_validator import validate_mcp_tool_input


BOOKING_SCHEMA = {
    "type": "object",
    "properties": {
        "flight_id": {"type": "string", "description": "Flight identifier"},
        "passengers": {
            "type": "array",
            "description": "Passengers on this booking (at least one)",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Passenger full name"},
                    "type": {
                        "type": "string",
                        "enum": ["adult", "child", "infant"],
                        "description": "Passenger type (default adult)",
                    },
                    "bags": {"type": "integer", "description": "Bag count"},
                },
                "required": ["name"],
            },
        },
    },
    "required": ["flight_id", "passengers"],
}


class TestBookingFailureShape:
    def test_hallucinated_key_reports_missing_and_unknown(self):
        problems = validate_mcp_tool_input(
            "mcp-demo____bookTicket",
            {"flight_id": "FL-7BF1", "passengers": [{"type": "adult", "fullname": "Harry Li"}]},
            BOOKING_SCHEMA,
        )
        joined = "; ".join(problems)
        assert "passengers[0].name is required but missing" in joined
        assert "unexpected property 'fullname'" in joined
        assert "did you mean 'name'?" in joined

    def test_valid_input_passes(self):
        assert (
            validate_mcp_tool_input(
                "mcp-demo____bookTicket",
                {
                    "flight_id": "FL-1",
                    "passengers": [{"name": "Jane", "type": "adult", "bags": 1}],
                },
                BOOKING_SCHEMA,
            )
            == []
        )


class TestRequiredAndTypes:
    def test_missing_required_top_level(self):
        problems = validate_mcp_tool_input("t", {"passengers": [{"name": "x"}]}, BOOKING_SCHEMA)
        assert any("flight_id is required" in p for p in problems)

    def test_type_mismatch(self):
        problems = validate_mcp_tool_input("t", {"flight_id": 123, "passengers": [{"name": "x"}]}, BOOKING_SCHEMA)
        assert any("must be a string, got number" in p for p in problems)

    def test_integer_rejects_boolean_and_fraction(self):
        problems = validate_mcp_tool_input(
            "t",
            {"flight_id": "F", "passengers": [{"name": "x", "bags": True}]},
            BOOKING_SCHEMA,
        )
        assert any("bags" in p and "number" in p for p in problems)

    def test_enum_violation(self):
        problems = validate_mcp_tool_input(
            "t",
            {"flight_id": "F", "passengers": [{"name": "x", "type": "pilot"}]},
            BOOKING_SCHEMA,
        )
        assert any("must be one of adult, child, infant" in p for p in problems)

    def test_date_format(self):
        schema = {
            "type": "object",
            "properties": {"date": {"type": "string", "format": "date"}},
            "required": ["date"],
        }
        assert validate_mcp_tool_input("t", {"date": "2026-12-26"}, schema) == []
        problems = validate_mcp_tool_input("t", {"date": "26/12/2026"}, schema)
        assert any("YYYY-MM-DD" in p for p in problems)


class TestListsAndNesting:
    def test_array_of_primitives_enum(self):
        schema = {
            "type": "object",
            "properties": {"seats": {"type": "array", "items": {"type": "string", "enum": ["A", "B"]}}},
        }
        assert validate_mcp_tool_input("t", {"seats": ["A"]}, schema) == []
        problems = validate_mcp_tool_input("t", {"seats": ["Z"]}, schema)
        assert any("seats[0]" in p and "must be one of A, B" in p for p in problems)

    def test_array_element_not_object(self):
        problems = validate_mcp_tool_input("t", {"passengers": ["Harry"]}, BOOKING_SCHEMA)
        assert any("passengers[0] must be an object" in p for p in problems)

    def test_unknown_array_element_key_suggested(self):
        problems = validate_mcp_tool_input(
            "t",
            {"passengers": [{"fullname": "Harry"}]},
            BOOKING_SCHEMA,
        )
        assert any("did you mean 'name'?" in p for p in problems)


class TestFailOpenAndUnknownKeys:
    def test_no_schema_fails_open(self):
        assert validate_mcp_tool_input("t", {"anything": 1}, None) == []
        assert validate_mcp_tool_input("t", {"anything": 1}, {}) == []

    def test_schema_without_properties_fails_open(self):
        # A schema that accepts arbitrary payloads must not flag every key.
        assert validate_mcp_tool_input("t", {"payload": {"a": 1}}, {"type": "object"}) == []

    def test_additional_properties_true_allows_extras(self):
        schema = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "additionalProperties": True,
        }
        assert validate_mcp_tool_input("t", {"name": "x", "extra": 1}, schema) == []

    def test_non_object_arguments(self):
        problems = validate_mcp_tool_input("t", ["not", "an", "object"], BOOKING_SCHEMA)
        assert problems == ["arguments must be an object, got array"]

    def test_null_values_do_not_flag_type(self):
        problems = validate_mcp_tool_input(
            "t", {"flight_id": "F", "passengers": [{"name": "x", "bags": None}]}, BOOKING_SCHEMA
        )
        assert not any("bags" in p for p in problems)
