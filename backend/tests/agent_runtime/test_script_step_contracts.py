"""Phase 3.5 tests — step-contract checking in the fully-scripted dispatch path.

Covers:

* script steps carry a declared input/output contract derived from the
  session's resolved contract (plan step contracts take precedence when the
  plan payload carries them);
* the script's returned ``result`` is validated against the output contract —
  a mismatch is the enumerated ``contract_mismatch`` fallback trigger to the
  LLM path, NEVER a run failure;
* a matching script produces a success envelope with
  ``producer.path = fully_scripted``, persisted through the same completion
  path as the LLM run (``mark_session_completed`` with the envelope).
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.agent_runtime.scripts import dispatch
from app.agent_runtime.scripts.fallback import (
    TRIGGER_CONTRACT_MISMATCH,
    TRIGGER_EXECUTION_ERROR,
    FallbackController,
)
from app.agent_runtime.scripts.runner import ContractMismatch
from app.agent_runtime.scripts.schemas import StepContract, StepGraph
from app.schemas.result_envelope import EnvelopeProducerPath, ResultEnvelope
from app.services.agents.io_contract import (
    build_contract_snapshot,
    result_contract_mismatches,
)


# ── Pure contract-check helper (io_contract) ──────────────────────────────────


class TestResultContractMismatches:
    def test_typed_dict_with_required_keys_matches(self):
        assert result_contract_mismatches(
            {"booking_ref": "BK-1", "note": None}, "typed",
            required_keys=["booking_ref"],
        ) == []

    def test_typed_missing_required_key_is_a_mismatch(self):
        problems = result_contract_mismatches(
            {"note": "x"}, "typed", required_keys=["booking_ref"],
        )
        assert problems and "booking_ref" in problems[0]

    def test_typed_string_result_is_a_mismatch(self):
        assert result_contract_mismatches("booking BK-1", "typed")

    def test_simplified_vocabulary_typed_accepts_object_only(self):
        # Simplified vocabulary: ``json`` folded away — ``typed`` is the only
        # scriptable declared type and is satisfied by a JSON object matching
        # the data type fields (arrays are not a typed output shape).
        assert result_contract_mismatches({"a": 1}, "typed") == []
        assert result_contract_mismatches([1, 2], "typed")
        assert result_contract_mismatches("text", "typed")
        # Legacy stored "json" normalises to text (never scriptable).
        assert result_contract_mismatches({"a": 1}, "json") != []

    def test_text_and_markdown_require_strings(self):
        assert result_contract_mismatches("# Report", "markdown") == []
        assert result_contract_mismatches("plain", "text") == []
        assert result_contract_mismatches({"a": 1}, "text")

    def test_legacy_auto_resolves_to_text_first(self):
        # Legacy auto is never silently scriptable: a dict mismatches.
        assert result_contract_mismatches({"a": 1}, "auto")


# ── Step contract attachment ──────────────────────────────────────────────────


def _typed_snapshot() -> Any:
    return build_contract_snapshot(
        stored_result_type="typed",
        input_type="typed",
        input_data_type={
            "id": str(uuid.uuid4()),
            "name": "BookingRequest",
            "slug": "booking-request",
            "schema_version": 2,
            "is_guided_representable": True,
            "schema": {
                "type": "object",
                "properties": {"origin": {"type": "string"}},
                "required": ["origin"],
            },
        },
        output_data_type={
            "id": str(uuid.uuid4()),
            "name": "Booking",
            "slug": "booking",
            "schema_version": 2,
            "is_guided_representable": True,
            "schema": {
                "type": "object",
                "properties": {
                    "booking_ref": {"type": "string"},
                },
                "required": ["booking_ref"],
            },
        },
    )


def _graph(result: Any = None) -> StepGraph:
    return StepGraph.model_validate(
        {
            "name": "booking-graph",
            "steps": [
                {
                    "kind": "transform",
                    "name": "build",
                    "op": "constant",
                    "value": (
                        {"booking_ref": "BK-001"} if result is None else result
                    ),
                    "output_key": "result",
                },
                {"kind": "output", "name": "final", "output_key": "result"},
            ],
        }
    )


class TestAttachStepContracts:
    def test_steps_inherit_the_session_contract(self):
        snapshot = _typed_snapshot()
        graph = _graph()
        output = dispatch._attach_step_contracts(graph, snapshot, plan_steps=None)

        assert output is not None
        assert output.result_type == "typed"
        assert output.data_type_slug == "booking"
        assert output.required_keys == ["booking_ref"]
        for step in graph.steps:
            assert step.output_contract is not None
            assert step.output_contract.result_type == "typed"
            # Input contract derives from the enforced input data type.
            assert step.input_contract is not None
            assert step.input_contract.result_type == "typed"
            assert step.input_contract.data_type_slug == "booking-request"

    def test_plan_step_contract_takes_precedence(self):
        snapshot = _typed_snapshot()
        graph = _graph()
        plan_steps = [
            {
                "name": "build",
                "output_contract": {
                    "result_type": "json",
                    "required_keys": [],
                },
            },
        ]
        output = dispatch._attach_step_contracts(graph, snapshot, plan_steps=plan_steps)
        build_step = graph.steps[0]
        assert build_step.output_contract is not None
        assert build_step.output_contract.result_type == "json"
        # Other steps keep the session contract.
        assert graph.steps[1].output_contract.result_type == "typed"
        assert output.result_type == "typed"

    def test_text_session_yields_semantic_step_contract(self):
        snapshot = build_contract_snapshot(
            stored_result_type="text", input_type="none",
        )
        graph = _graph()
        output = dispatch._attach_step_contracts(graph, snapshot)
        assert output is not None
        assert output.result_type == "text"


class TestCheckResultContract:
    def test_matching_result_passes(self):
        contract = StepContract(
            result_type="typed", required_keys=["booking_ref"],
        )
        dispatch._check_result_contract({"booking_ref": "BK-1"}, contract)

    def test_mismatch_raises_the_enumerated_trigger(self):
        contract = StepContract(
            result_type="typed", required_keys=["booking_ref"],
        )
        with pytest.raises(ContractMismatch) as excinfo:
            dispatch._check_result_contract({"wrong": 1}, contract)
        assert "booking_ref" in str(excinfo.value)

    def test_no_contract_is_a_pass(self):
        dispatch._check_result_contract("anything", None)


def test_contract_mismatch_is_an_enumerated_fallback_trigger():
    """The mismatch classifies under its own enumerated trigger — never the
    generic execution-error trigger, and never a run failure."""
    controller = FallbackController(registry_client=SimpleNamespace())  # type: ignore[arg-type]
    trigger, _detail = controller._classify(ContractMismatch("shape mismatch"))
    assert trigger == TRIGGER_CONTRACT_MISMATCH
    assert trigger != TRIGGER_EXECUTION_ERROR


# ── Dispatch-level behaviour ──────────────────────────────────────────────────


class _FakeRegistryClient:
    def __init__(self) -> None:
        self.executions: list[dict[str, Any]] = []
        self.fallbacks: list[dict[str, Any]] = []

    async def report_execution(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.executions.append(payload)
        return {"id": f"exec-{len(self.executions)}"}

    async def report_fallback(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.fallbacks.append(payload)
        return {"id": f"fb-{len(self.fallbacks)}"}

    async def report_repair(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"repaired_version_id": None}

    async def get_version(self, version_id: str) -> dict[str, Any]:
        return {"lifecycle_status": "draft"}


def _serving(result: Any = None) -> dispatch._ServingScript:
    return dispatch._ServingScript(
        script_definition_id="def-1",
        script_definition_name="optimized-abc12345",
        script_version_id=str(uuid.uuid4()),
        script_version_label="v1",
        graph_json=_graph(result).model_dump(mode="json"),
        fully_scripted=True,
        is_optimized_artifact=True,
    )


def _contract_context(snapshot: Any) -> dict[str, Any]:
    return {"contract": snapshot.as_dict()}


async def _run_script_path_harness(
    monkeypatch: pytest.MonkeyPatch,
    *,
    snapshot: Any,
    plan_id: str | None = None,
    script_result: Any = None,
) -> tuple[Any, Any, Any]:
    """Harness for ``_run_script_path``: fake data client, registry, LLM path."""
    data_client = SimpleNamespace(
        get_agent_context=None,
        log_execution_event=None,
        mark_session_completed=None,
    )
    # Use a real AsyncMock surface so assertions read naturally.
    from unittest.mock import AsyncMock

    data_client.get_agent_context = AsyncMock(
        return_value=_contract_context(snapshot)
    )
    data_client.log_execution_event = AsyncMock()
    data_client.mark_session_completed = AsyncMock()

    registry = _FakeRegistryClient()

    ran_llm = {"count": 0}

    async def run_llm() -> None:
        ran_llm["count"] += 1

    async def _no_autocompile(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(dispatch, "_schedule_autocompile", _no_autocompile)

    await dispatch._run_script_path(
        session_id=str(uuid.uuid4()),
        agent_type_id=str(uuid.uuid4()),
        data_client=data_client,
        cert_manager=SimpleNamespace(),  # no cert attrs → no set_certificate call
        registry_client=registry,  # type: ignore[arg-type]
        serving=_serving(result=script_result),
        run_llm=run_llm,
        input_data={"origin": "PAR"},
        plan_id=plan_id,
    )
    return data_client, registry, ran_llm


class TestFullyScriptedEnvelopeAndFallback:
    @pytest.mark.asyncio
    async def test_matching_script_persists_fully_scripted_envelope(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        snapshot = _typed_snapshot()
        plan_id = str(uuid.uuid4())
        data_client, registry, ran_llm = await _run_script_path_harness(
            monkeypatch, snapshot=snapshot, plan_id=plan_id,
        )

        # Zero-LLM: the script satisfied the contract and completed the session.
        assert ran_llm["count"] == 0
        data_client.mark_session_completed.assert_awaited_once()
        envelope = data_client.mark_session_completed.await_args.args[1]
        assert isinstance(envelope, ResultEnvelope)
        assert envelope.status.value == "completed"
        assert envelope.result_type.value == "typed"
        assert envelope.result == {"booking_ref": "BK-001"}
        assert envelope.producer.path is EnvelopeProducerPath.fully_scripted
        assert str(envelope.producer.plan_id) == plan_id
        assert envelope.producer.script_version_id is not None
        assert envelope.producer.telemetry.get("tools_invoked") == []

    @pytest.mark.asyncio
    async def test_contract_mismatch_falls_back_to_llm_and_never_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mismatched step result is a recorded fallback trigger to the LLM
        path — the session never fails because a contract mismatched."""
        # Session declares typed/booking_ref; the script returns free text.
        snapshot = _typed_snapshot()
        data_client, registry, ran_llm = await _run_script_path_harness(
            monkeypatch, snapshot=snapshot, script_result="booking BK-001 confirmed",
        )

        # The LLM path took over (its own envelope/completion is its business).
        assert ran_llm["count"] == 1
        data_client.mark_session_completed.assert_not_awaited()

        # The mismatch was recorded as the enumerated trigger.
        assert registry.executions
        assert registry.executions[0]["outcome"] == "fell_back"
        assert registry.fallbacks
        assert registry.fallbacks[0]["trigger_reason"] == TRIGGER_CONTRACT_MISMATCH
        assert "typed" in registry.fallbacks[0]["failure_detail"]

        # The fallback handoff is visible in the execution log stream.
        shipped = [
            call.args for call in data_client.log_execution_event.await_args_list
        ]
        fallback_events = [
            args for args in shipped
            if len(args) > 1 and args[1] == "script_fallback_to_llm"
        ]
        assert fallback_events, "fallback to LLM must be recorded in the log stream"

    @pytest.mark.asyncio
    async def test_text_contract_mismatch_on_dict_result_falls_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A text-declared session served by a script returning a dict is a
        mismatch too (declared type, never payload appearance)."""
        snapshot = build_contract_snapshot(
            stored_result_type="text", input_type="none",
        )
        data_client, registry, ran_llm = await _run_script_path_harness(
            monkeypatch, snapshot=snapshot, script_result={"rendered": "doc"},
        )
        assert ran_llm["count"] == 1
        assert registry.fallbacks[0]["trigger_reason"] == TRIGGER_CONTRACT_MISMATCH

    @pytest.mark.asyncio
    async def test_no_snapshot_is_fail_open_no_contract_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without a resolvable snapshot there is no contract checking and no
        fallback — the successful script result still completes the session."""
        from unittest.mock import AsyncMock

        data_client = SimpleNamespace(
            get_agent_context=AsyncMock(side_effect=RuntimeError("cc down")),
            log_execution_event=AsyncMock(),
            mark_session_completed=AsyncMock(),
        )
        registry = _FakeRegistryClient()
        ran_llm = {"count": 0}

        async def run_llm() -> None:
            ran_llm["count"] += 1

        async def _no_autocompile(*_args: Any, **_kwargs: Any) -> None:
            return None

        monkeypatch.setattr(dispatch, "_schedule_autocompile", _no_autocompile)

        await dispatch._run_script_path(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(uuid.uuid4()),
            data_client=data_client,
            cert_manager=SimpleNamespace(),
            registry_client=registry,  # type: ignore[arg-type]
            serving=_serving(),
            run_llm=run_llm,
            input_data={},
        )
        # Fail-open: the script SUCCEEDED, so the script path completes the
        # session with the envelope and run_llm never runs.
        assert ran_llm["count"] == 0
        data_client.mark_session_completed.assert_awaited_once()
        envelope = data_client.mark_session_completed.await_args.args[1]
        assert envelope.producer.path is EnvelopeProducerPath.fully_scripted
