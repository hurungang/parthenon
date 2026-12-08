"""Decision tool answer contract — pure derivation, projection and drift.

The contract is the persisted answer shape: it is derived from the tool's
questions on save, projected back into questions at execution, and compared
with a saved snapshot of the input data type to warn about drift.
"""
from __future__ import annotations

from app.services.system_one.decision_contract import (
    build_contract_from_fields,
    build_contract_from_questions,
    contract_fields,
    diff_input_signature,
    input_signature,
    questions_from_contract,
)


class _Q:
    """Minimal question stand-in (the ORM model needs no session here)."""

    def __init__(self, key, qtype, criteria=None, required=True, instructions=None):
        self.question_key = key
        self.question_type = qtype
        self.criteria_options = criteria
        self.is_required = required
        self.instructions = instructions


class TestContractFromQuestions:
    def test_choice_question_becomes_option_field(self):
        contract = build_contract_from_questions(
            [_Q("slot", "choice", {"flight_1": "first", "flight_2": "second"})]
        )
        field = contract["fields"][0]
        assert field["key"] == "slot"
        assert field["type"] == "choice"
        assert field["required"] is True
        assert field["options"] == [
            {"key": "flight_1", "description": "first"},
            {"key": "flight_2", "description": "second"},
        ]

    def test_score_question_carries_the_rubric(self):
        contract = build_contract_from_questions(
            [_Q("confidence", "score", ["low", "high"])]
        )
        assert contract["fields"][0]["type"] == "score"
        assert contract["fields"][0]["rubric"] == ["low", "high"]

    def test_noul_question_has_no_constraints(self):
        contract = build_contract_from_questions([_Q("approved", "noul")])
        field = contract["fields"][0]
        assert field["type"] == "noul"
        assert "options" not in field and "rubric" not in field

    def test_order_and_optional_flag_are_preserved(self):
        contract = build_contract_from_questions(
            [
                _Q("first", "choice", {"a": "A"}),
                _Q("second", "noul", required=False, instructions="why"),
            ]
        )
        assert [f["key"] for f in contract["fields"]] == ["first", "second"]
        assert contract["fields"][1]["required"] is False
        assert contract["fields"][1]["instructions"] == "why"

    def test_blank_keys_are_skipped(self):
        contract = build_contract_from_questions([_Q("  ", "choice", {"a": "A"})])
        assert contract["fields"] == []


class TestLegacySeeding:
    def test_enum_number_boolean_string_map_to_question_types(self):
        contract = build_contract_from_fields(
            [
                {"name": "status", "type": "enum", "enum_values": ["a", "b"]},
                {"name": "score", "type": "number"},
                {"name": "ok", "type": "boolean"},
                {"name": "note", "type": "string", "description": "free text"},
            ]
        )
        by_key = {f["key"]: f for f in contract["fields"]}
        assert by_key["status"]["type"] == "choice"
        assert [o["key"] for o in by_key["status"]["options"]] == ["a", "b"]
        assert by_key["score"]["type"] == "score"
        assert by_key["score"]["rubric"]
        assert by_key["ok"]["type"] == "noul"
        assert by_key["note"]["type"] == "choice"
        assert by_key["note"]["instructions"] == "free text"

    def test_non_list_fields_are_tolerated(self):
        assert build_contract_from_fields(None)["fields"] == []
        assert build_contract_from_fields({"nope": True})["fields"] == []


class TestProjection:
    def test_contract_round_trips_into_questions(self):
        original = [
            _Q("slot", "choice", {"flight_1": "first"}),
            _Q("confidence", "score", ["low", "high"]),
            _Q("approved", "noul", required=False),
        ]
        contract = build_contract_from_questions(original)
        projection = questions_from_contract(contract)
        assert [q.question_key for q in projection] == [
            "slot",
            "confidence",
            "approved",
        ]
        assert projection[0].criteria_options == {"flight_1": "first"}
        assert projection[1].criteria_options == ["low", "high"]
        assert projection[2].criteria_options is None
        assert projection[2].is_required is False

    def test_contract_fields_tolerates_missing_document(self):
        assert contract_fields(None) == []
        assert contract_fields({}) == []


class TestInputDrift:
    FIELDS = [
        {"name": "origin", "type": "string"},
        {"name": "passengers", "type": "array", "is_list": True},
    ]

    def test_identical_signature_reports_no_drift(self):
        stored = input_signature(self.FIELDS)
        current = input_signature(self.FIELDS)
        assert diff_input_signature(stored, current) is None

    def test_added_and_removed_fields_are_named(self):
        stored = input_signature(self.FIELDS)
        current = input_signature(
            [{"name": "origin", "type": "string"}, {"name": "tier", "type": "string"}]
        )
        drift = diff_input_signature(stored, current)
        assert drift is not None
        assert drift["added"] == ["tier"]
        assert drift["removed"] == ["passengers"]

    def test_type_change_is_reported(self):
        stored = input_signature(self.FIELDS)
        current = input_signature(
            [
                {"name": "origin", "type": "number"},
                {"name": "passengers", "type": "array", "is_list": True},
            ]
        )
        drift = diff_input_signature(stored, current)
        assert drift is not None
        assert drift["type_changed"] == ["origin"]

    def test_list_flag_change_is_reported(self):
        stored = input_signature(self.FIELDS)
        current = input_signature(
            [
                {"name": "origin", "type": "string"},
                {"name": "passengers", "type": "array", "is_list": False},
            ]
        )
        drift = diff_input_signature(stored, current)
        assert drift is not None
        assert drift["type_changed"] == ["passengers"]

    def test_no_saved_signature_never_nags(self):
        assert diff_input_signature(None, input_signature(self.FIELDS)) is None
