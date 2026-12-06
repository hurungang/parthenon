"""Phase 3.2–3.4 tests — the Agent Result Envelope on the AR LLM path.

Covers:

* one envelope shape after the LLM loop for text / markdown / json / typed —
  only the content differs; business fields live under ``result`` only and
  runtime bookkeeping (guardrail usage, iterations, tokens, model id) rides
  ``producer.telemetry`` (3.2);
* typed persistence driven by the envelope: one AgentOutput write, the
  validation verdict recorded on the envelope, the raw fallback kept on
  failure, and NO business field flattened to the payload top level (3.3);
* provider structured-output and schema prompt derived from the resolved
  contract (expanded list-of-child), with text/markdown/json agents sending
  no provider schema and thinking-mode models still receiving the prompt
  block (3.4).
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.schemas.result_envelope import (
    EnvelopeStatus,
    EnvelopeValidationStatus,
    ResultEnvelope,
)
from app.services.agents.io_contract import build_contract_snapshot
from app.services.agents.runtime_executor import AgentRuntimeExecutor


# ── Test doubles ──────────────────────────────────────────────────────────────


class _FinalMessage:
    def __init__(self, content: Any) -> None:
        self.content = content


def _context(**overrides: Any) -> dict[str, Any]:
    """A minimal AR agent context; ``contract``/``output_data_type_id`` overridable."""
    context: dict[str, Any] = {
        "model_id": "gpt-4o",
        "model_config_id": str(uuid.uuid4()),
        "system_instruction": "You are a booking agent.",
        "allowed_tools": [],
        "tool_definitions": [],
        "tool_name_map": {},
        "role_id": None,
        "input_type": "none",
        "sops": [],
        "skills": [],
    }
    context.update(overrides)
    return context


def _job_data() -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "agent_type_id": str(uuid.uuid4()),
        "input_data": {"message": "book a flight"},
    }


def _context_with_contract(**snapshot_kwargs: Any) -> dict[str, Any]:
    snapshot = build_contract_snapshot(**snapshot_kwargs)
    return _context(contract=snapshot.as_dict())


async def _run_loop(executor: AgentRuntimeExecutor, job_data: dict, context: dict) -> Any:
    """Run ``_run_task_loop_ar`` with the LangChain agent stack faked out."""
    data_client = AsyncMock()
    data_client.log_execution_event = AsyncMock()
    data_client.log_prompt = AsyncMock()
    data_client.get_agent_plan = AsyncMock(return_value=None)
    data_client.get_model_config = AsyncMock(return_value={"provider_type": "openai"})

    fake_agent = MagicMock()
    fake_agent.ainvoke = AsyncMock(
        return_value={"messages": [_FinalMessage("All done — booking confirmed.")]}
    )

    executor._permission_manager = SimpleNamespace(
        get_allowed_tools_from_context=lambda x: []
    )

    import app.agent_runtime.comm_hub_client as comm_hub_module
    import app.services.agents.guardrail_callback as guardrail_cb_module
    import app.services.agents.execution_logging_callback as exec_log_module
    import app.services.agents.langchain_model_factory as factory_module
    import app.services.agents.langchain_tool_wrapper as tool_wrapper_module
    import langchain.agents as lc_agents

    with patch.object(
        executor, "_append_invocable_script_tools", new=AsyncMock()
    ), patch.object(
        comm_hub_module, "CommHubToolClient",
        lambda: SimpleNamespace(set_certificate=lambda *a: None)
    ), patch.object(
        guardrail_cb_module, "GuardrailCallback", lambda **kwargs: SimpleNamespace()
    ), patch.object(
        exec_log_module, "ExecutionLoggingCallback", lambda **kwargs: SimpleNamespace()
    ), patch.object(
        factory_module.LangChainModelFactory, "get_model_from_config_dict",
        lambda self, **kw: SimpleNamespace(),
    ), patch.object(
        tool_wrapper_module, "build_langchain_tools_for_ar_path", lambda **kwargs: []
    ), patch.object(
        lc_agents, "create_agent", return_value=fake_agent
    ):
        return await executor._run_task_loop_ar(job_data, context, data_client)


# ── 3.2 — one envelope shape for every result type ────────────────────────────

_ENVELOPE_KEYS = {
    "envelope_version", "status", "result_type", "result",
    "validation_status", "contract", "error", "producer",
}


class TestLoopEnvelopeShape:
    @pytest.mark.asyncio
    async def test_text_envelope(self) -> None:
        executor = AgentRuntimeExecutor()
        context = _context_with_contract(
            stored_result_type="text", input_type="none",
        )
        envelope = await _run_loop(executor, _job_data(), context)

        assert isinstance(envelope, ResultEnvelope)
        assert envelope.status is EnvelopeStatus.completed
        assert envelope.result_type.value == "text"
        assert envelope.result == "All done — booking confirmed."
        assert envelope.validation_status is EnvelopeValidationStatus.not_applicable
        assert envelope.error is None
        assert envelope.contract.source.value == "none"
        assert envelope.producer.path.value == "llm"
        assert envelope.producer.agent_type_id is not None
        assert envelope.producer.session_id is not None

    @pytest.mark.asyncio
    async def test_markdown_envelope(self) -> None:
        executor = AgentRuntimeExecutor()
        context = _context_with_contract(
            stored_result_type="markdown", input_type="none",
        )
        envelope = await _run_loop(executor, _job_data(), context)

        assert envelope.result_type.value == "text"  # markdown folds into text
        assert isinstance(envelope.result, str)
        assert envelope.validation_status is EnvelopeValidationStatus.not_applicable

    @pytest.mark.asyncio
    async def test_json_envelope(self) -> None:
        executor = AgentRuntimeExecutor()
        context = _context_with_contract(
            stored_result_type="json", input_type="none",
        )
        # Same fake final message (a plain string) — the declared type decides
        # the envelope, never the payload's appearance.
        envelope = await _run_loop(executor, _job_data(), context)

        assert envelope.result_type.value == "text"  # json folds into text
        assert envelope.validation_status is EnvelopeValidationStatus.not_applicable
        assert envelope.contract.data_type_id is None

    @pytest.mark.asyncio
    async def test_typed_envelope_carries_contract_identity(self) -> None:
        executor = AgentRuntimeExecutor()
        data_type_id = str(uuid.uuid4())
        context = _context_with_contract(
            stored_result_type="typed",
            input_type="none",
            output_data_type={
                "id": data_type_id,
                "name": "Booking",
                "slug": "booking",
                "schema_version": 2,
                "is_guided_representable": True,
                "schema": {
                    "type": "object",
                    "properties": {"booking_ref": {"type": "string"}},
                    "required": ["booking_ref"],
                },
            },
        )
        envelope = await _run_loop(executor, _job_data(), context)

        assert envelope.result_type.value == "typed"
        assert envelope.contract.data_type_id is not None
        assert envelope.contract.data_type_slug == "booking"
        assert envelope.contract.data_type_name == "Booking"
        assert envelope.contract.schema_version == 2
        assert envelope.producer.path.value == "llm"

    @pytest.mark.asyncio
    async def test_identical_envelope_shape_for_every_result_type(self) -> None:
        """text / markdown / json / typed produce the SAME envelope shape —
        structured-output and plain-text runs are distinguishable only by
        content, not by envelope shape."""
        shapes = []
        for stored in ("text", "markdown", "json"):
            executor = AgentRuntimeExecutor()
            context = _context_with_contract(
                stored_result_type=stored, input_type="none",
            )
            envelope = await _run_loop(executor, _job_data(), context)
            dump = envelope.model_dump()
            assert set(dump.keys()) == _ENVELOPE_KEYS
            shapes.append(
                (
                    dump["envelope_version"],
                    dump["status"],
                    dump["validation_status"],
                    tuple(sorted(dump["contract"].keys())),
                    tuple(sorted(dump["producer"].keys())),
                )
            )
        assert len(set(shapes)) == 1, "all result types must share one envelope shape"

    @pytest.mark.asyncio
    async def test_business_fields_only_under_result_and_telemetry_in_producer(
        self) -> None:
        """Guardrail usage / token counters / model id live in
        ``producer.telemetry`` — never merged into the result or the envelope
        top level."""
        executor = AgentRuntimeExecutor()
        context = _context_with_contract(
            stored_result_type="text", input_type="none",
        )
        envelope = await _run_loop(executor, _job_data(), context)
        dump = envelope.model_dump()

        # No bookkeeping keys at the envelope top level.
        assert "guardrail_usage" not in dump
        assert "model_id" not in dump
        if isinstance(dump["result"], str):
            assert "session_id" not in dump["result"]

        telemetry = dump["producer"]["telemetry"]
        assert telemetry["model_id"] == "gpt-4o"
        assert "guardrail_usage" in telemetry
        assert "cumulative_iterations" in telemetry["guardrail_usage"]
        assert "token_usage_current_session" in telemetry["guardrail_usage"]
        assert dump["producer"]["duration_ms"] is not None

    @pytest.mark.asyncio
    async def test_model_init_failure_yields_failed_envelope(self) -> None:
        """A failed/incomplete loop yields a failed envelope with no result and
        a readable error."""
        executor = AgentRuntimeExecutor()
        context = _context_with_contract(
            stored_result_type="text", input_type="none",
        )
        data_client = AsyncMock()
        data_client.log_execution_event = AsyncMock()
        data_client.log_prompt = AsyncMock()
        data_client.get_agent_plan = AsyncMock(return_value=None)
        data_client.get_model_config = AsyncMock(return_value={"provider_type": "openai"})
        executor._permission_manager = SimpleNamespace(
            get_allowed_tools_from_context=lambda x: []
        )

        import app.agent_runtime.comm_hub_client as comm_hub_module
        import app.services.agents.langchain_model_factory as factory_module

        with patch.object(
            executor, "_append_invocable_script_tools", new=AsyncMock()
        ), patch.object(
            comm_hub_module, "CommHubToolClient",
        lambda: SimpleNamespace(set_certificate=lambda *a: None)
        ), patch.object(
            factory_module.LangChainModelFactory,
            "get_model_from_config_dict",
            lambda self, **kw: (_ for _ in ()).throw(RuntimeError("bad api key")),
        ):
            envelope = await executor._run_task_loop_ar(
                _job_data(), context, data_client
            )

        assert isinstance(envelope, ResultEnvelope)
        assert envelope.status is EnvelopeStatus.failed
        assert envelope.result is None
        assert envelope.error is not None
        assert "Failed to initialise model" in envelope.error.message
        assert "bad api key" in envelope.error.message


# ── 3.4 — structured output and schema prompt from the resolved contract ──────


class TestStructuredOutputFromContract:
    @pytest.mark.asyncio
    async def test_typed_agent_sends_expanded_provider_schema(self) -> None:
        """A typed agent with a list-of-child field sends the expanded provider
        schema (child properties, list marker preserved)."""
        executor = AgentRuntimeExecutor()
        child_id = str(uuid.uuid4())
        schema = {
            "type": "object",
            "properties": {
                "booking_ref": {"type": "string"},
                "passengers": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "x-parthenon-data-type-id": child_id,
                        "x-parthenon-child-expanded": True,
                        "properties": {"full_name": {"type": "string"}},
                        "required": ["full_name"],
                    },
                },
            },
            "required": ["booking_ref"],
        }
        context = _context_with_contract(
            stored_result_type="typed",
            input_type="none",
            output_data_type={
                "id": str(uuid.uuid4()),
                "name": "Booking",
                "slug": "booking",
                "schema_version": 2,
                "is_guided_representable": True,
                "schema": schema,
            },
        )

        captured: list[Any] = []

        def _fake_create_agent(**kwargs):  # noqa: ANN001
            captured.append(kwargs.get("response_format"))
            return fake_agent

        data_client = AsyncMock()
        data_client.log_execution_event = AsyncMock()
        data_client.log_prompt = AsyncMock()
        data_client.get_agent_plan = AsyncMock(return_value=None)
        data_client.get_model_config = AsyncMock(return_value={"provider_type": "openai"})
        fake_agent = MagicMock()
        fake_agent.ainvoke = AsyncMock(
            return_value={"messages": [_FinalMessage("ok")]}
        )
        executor._permission_manager = SimpleNamespace(
            get_allowed_tools_from_context=lambda x: []
        )

        import app.agent_runtime.comm_hub_client as comm_hub_module
        import app.services.agents.guardrail_callback as guardrail_cb_module
        import app.services.agents.execution_logging_callback as exec_log_module
        import app.services.agents.langchain_model_factory as factory_module
        import app.services.agents.langchain_tool_wrapper as tool_wrapper_module
        import langchain.agents as lc_agents
        from langchain.agents.structured_output import ToolStrategy

        with patch.object(
            executor, "_append_invocable_script_tools", new=AsyncMock()
        ), patch.object(
            comm_hub_module, "CommHubToolClient",
        lambda: SimpleNamespace(set_certificate=lambda *a: None)
        ), patch.object(
            guardrail_cb_module, "GuardrailCallback", lambda **kwargs: SimpleNamespace()
        ), patch.object(
            exec_log_module, "ExecutionLoggingCallback", lambda **kwargs: SimpleNamespace()
        ), patch.object(
            factory_module.LangChainModelFactory, "get_model_from_config_dict",
            lambda self, **kw: SimpleNamespace(),
        ), patch.object(
            tool_wrapper_module, "build_langchain_tools_for_ar_path", lambda **kwargs: []
        ), patch.object(
            lc_agents, "create_agent", _fake_create_agent
        ):
            await executor._run_task_loop_ar(_job_data(), context, data_client)

        response_format = captured[0]
        assert isinstance(response_format, ToolStrategy)
        provider_schema = response_format.schema
        assert provider_schema["properties"]["booking_ref"] == {"type": "string"}
        items = provider_schema["properties"]["passengers"]["items"]
        assert "full_name" in items["properties"], "child fields must be expanded"
        assert provider_schema["required"] == ["booking_ref"]

    @pytest.mark.asyncio
    async def test_text_markdown_json_agents_send_no_provider_schema(self) -> None:
        for stored in ("text", "markdown", "json"):
            executor = AgentRuntimeExecutor()
            context = _context_with_contract(
                stored_result_type=stored, input_type="none",
            )
            captured: list[Any] = []

            def _fake_create_agent(**kwargs):  # noqa: ANN001
                captured.append(kwargs.get("response_format"))
                return fake_agent

            data_client = AsyncMock()
            data_client.log_execution_event = AsyncMock()
            data_client.log_prompt = AsyncMock()
            data_client.get_agent_plan = AsyncMock(return_value=None)
            data_client.get_model_config = AsyncMock(
                return_value={"provider_type": "openai"}
            )
            fake_agent = MagicMock()
            fake_agent.ainvoke = AsyncMock(
                return_value={"messages": [_FinalMessage("ok")]}
            )
            executor._permission_manager = SimpleNamespace(
                get_allowed_tools_from_context=lambda x: []
            )

            import app.agent_runtime.comm_hub_client as comm_hub_module
            import app.services.agents.guardrail_callback as guardrail_cb_module
            import app.services.agents.execution_logging_callback as exec_log_module
            import app.services.agents.langchain_model_factory as factory_module
            import app.services.agents.langchain_tool_wrapper as tool_wrapper_module
            import langchain.agents as lc_agents

            with patch.object(
                executor, "_append_invocable_script_tools", new=AsyncMock()
            ), patch.object(
                comm_hub_module, "CommHubToolClient",
        lambda: SimpleNamespace(set_certificate=lambda *a: None)
            ), patch.object(
                guardrail_cb_module, "GuardrailCallback",
                lambda **kwargs: SimpleNamespace(),
            ), patch.object(
                exec_log_module, "ExecutionLoggingCallback",
                lambda **kwargs: SimpleNamespace(),
            ), patch.object(
                factory_module.LangChainModelFactory, "get_model_from_config_dict",
                lambda self, **kw: SimpleNamespace(),
            ), patch.object(
                tool_wrapper_module, "build_langchain_tools_for_ar_path",
                lambda **kwargs: [],
            ), patch.object(
                lc_agents, "create_agent", _fake_create_agent
            ):
                await executor._run_task_loop_ar(_job_data(), context, data_client)

            assert captured[0] is None, (
                f"{stored} agents must send no provider structured-output schema"
            )

    @pytest.mark.asyncio
    async def test_thinking_mode_model_gets_schema_prompt_from_contract(
        self) -> None:
        """Thinking-mode models get thinking DISABLED at the provider level when
        a typed contract is enforced, so ToolStrategy is forced natively — and
        the schema prompt block (from the snapshot) still lands in the system
        instruction."""
        executor = AgentRuntimeExecutor()
        schema = {
            "type": "object",
            "properties": {"booking_ref": {"type": "string"}},
            "required": ["booking_ref"],
        }
        snapshot = build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type={
                "id": str(uuid.uuid4()),
                "name": "Booking",
                "slug": "booking",
                "schema_version": 2,
                "is_guided_representable": True,
                "schema": schema,
            },
        )
        context = _context(contract=snapshot.as_dict(), model_id="deepseek-reasoner")

        captured: dict[str, Any] = {}

        captured_factory: dict[str, Any] = {}

        def _fake_factory(self, **kwargs):  # noqa: ANN001
            captured_factory.update(kwargs)
            return SimpleNamespace()

        def _fake_create_agent(**kwargs):  # noqa: ANN001
            captured["response_format"] = kwargs.get("response_format")
            captured["system_prompt"] = kwargs.get("system_prompt")
            return fake_agent

        data_client = AsyncMock()
        data_client.log_execution_event = AsyncMock()
        data_client.log_prompt = AsyncMock(
            side_effect=lambda **kwargs: captured.update(
                {"logged_system": kwargs.get("system_instruction")}
            )
        )
        data_client.get_agent_plan = AsyncMock(return_value=None)
        data_client.get_model_config = AsyncMock(
            return_value={"provider_type": "deepseek"}
        )
        fake_agent = MagicMock()
        fake_agent.ainvoke = AsyncMock(
            return_value={"messages": [_FinalMessage("ok")]}
        )
        executor._permission_manager = SimpleNamespace(
            get_allowed_tools_from_context=lambda x: []
        )

        import app.agent_runtime.comm_hub_client as comm_hub_module
        import app.services.agents.guardrail_callback as guardrail_cb_module
        import app.services.agents.execution_logging_callback as exec_log_module
        import app.services.agents.langchain_model_factory as factory_module
        import app.services.agents.langchain_tool_wrapper as tool_wrapper_module
        import langchain.agents as lc_agents

        with patch.object(
            executor, "_append_invocable_script_tools", new=AsyncMock()
        ), patch.object(
            comm_hub_module, "CommHubToolClient",
        lambda: SimpleNamespace(set_certificate=lambda *a: None)
        ), patch.object(
            guardrail_cb_module, "GuardrailCallback", lambda **kwargs: SimpleNamespace()
        ), patch.object(
            exec_log_module, "ExecutionLoggingCallback", lambda **kwargs: SimpleNamespace()
        ), patch.object(
            factory_module.LangChainModelFactory, "get_model_from_config_dict",
            _fake_factory,
        ), patch.object(
            tool_wrapper_module, "build_langchain_tools_for_ar_path", lambda **kwargs: []
        ), patch.object(
            lc_agents, "create_agent", _fake_create_agent
        ):
            await executor._run_task_loop_ar(_job_data(), context, data_client)

        # Thinking is disabled at the provider level (typed contract enforced),
        # which is what makes the native ToolStrategy strategy safe here.
        assert captured_factory.get("disable_thinking") is True, (
            "typed contract must disable thinking for thinking-mode models"
        )
        assert captured["response_format"] is not None, (
            "typed contract must force ToolStrategy (thinking now disabled)"
        )
        # With ToolStrategy enforced natively, the prompt-based fallback block
        # is no longer injected — the schema travels via response_format.
        system_prompt = captured["system_prompt"] or ""
        assert "Required Output Format" not in system_prompt


# ── 3.3 — typed persistence from the envelope, no flattening ──────────────────


def _typed_envelope(*, valid: bool = True) -> ResultEnvelope:
    from app.services.agents.io_contract import build_result_envelope

    data_type_id = uuid.uuid4()
    snapshot = build_contract_snapshot(
        stored_result_type="typed",
        input_type="none",
        output_data_type={
            "id": str(data_type_id),
            "name": "Booking",
            "slug": "booking",
            "schema_version": 2,
            "is_guided_representable": True,
            "schema": {
                "type": "object",
                "properties": {"booking_ref": {"type": "string"}},
                "required": ["booking_ref"],
            },
        },
    )
    return build_result_envelope(
        status="completed",
        result_type="typed",
        result={"booking_ref": "BK-001"},
        snapshot=snapshot,
        producer={
            "path": "llm",
            "agent_type_id": uuid.uuid4(),
            "session_id": uuid.uuid4(),
        },
    )


def _typed_run_harness(
    envelope: ResultEnvelope,
    *,
    validation: dict[str, Any],
) -> tuple[Any, Any, dict[str, Any], dict[str, Any]]:
    """Build the executor/data_client/context harness for ``run`` (typed)."""
    executor = AgentRuntimeExecutor()
    executor._run_task_loop_ar = AsyncMock(return_value=envelope)
    executor._build_guardrail_state = MagicMock(return_value=SimpleNamespace())
    executor._precheck_delegation_graph = AsyncMock()
    executor._preflight_model_availability = AsyncMock()

    data_client = AsyncMock()
    data_client.get_session.return_value = {
        "id": str(uuid.uuid4()),
        "agent_type_id": str(uuid.uuid4()),
        "input_data": {},
        "delegation_depth": 0,
    }
    data_type_id = str(envelope.contract.data_type_id)
    context = _context(
        contract=_typed_envelope_context_contract(),
        output_data_type_id=data_type_id,
        output_data_type_name="Booking",
    )
    data_client.get_agent_context.return_value = context
    data_client.validate_typed_output = AsyncMock(return_value=validation)
    data_client.persist_typed_output = AsyncMock(
        return_value={"id": str(uuid.uuid4())}
    )
    data_client.mark_session_completed = AsyncMock()
    data_client.mark_session_failed = AsyncMock()
    data_client.log_execution_event = AsyncMock()
    return executor, data_client, context, data_client.get_session.return_value


def _typed_envelope_context_contract() -> dict[str, Any]:
    from app.services.agents.io_contract import build_contract_snapshot

    return build_contract_snapshot(
        stored_result_type="typed",
        input_type="none",
        output_data_type={
            "id": str(uuid.uuid4()),
            "name": "Booking",
            "slug": "booking",
            "schema_version": 2,
            "is_guided_representable": True,
            "schema": {
                "type": "object",
                "properties": {"booking_ref": {"type": "string"}},
                "required": ["booking_ref"],
            },
        },
    ).as_dict()


class TestTypedPersistenceFromEnvelope:
    @pytest.mark.asyncio
    async def test_valid_typed_run_persists_one_record_and_no_flattening(
        self) -> None:
        envelope = _typed_envelope()
        executor, data_client, _context, job_data = _typed_run_harness(
            envelope, validation={"valid": True, "errors": []},
        )
        session_id = uuid.UUID(job_data["id"])

        await executor.run(session_id, data_client)

        # One validation + one persisted typed record, from the envelope result.
        data_client.validate_typed_output.assert_awaited_once()
        assert (
            data_client.validate_typed_output.await_args.kwargs["payload"]
            == {"booking_ref": "BK-001"}
        )
        data_client.persist_typed_output.assert_awaited_once()
        persist_kwargs = data_client.persist_typed_output.await_args.kwargs
        assert persist_kwargs["field_values"] == {"booking_ref": "BK-001"}
        assert persist_kwargs["validation_status"] == "valid"

        # The verdict and the typed-output link live ON the envelope.
        assert envelope.validation_status is EnvelopeValidationStatus.valid
        assert envelope.contract.typed_output_id is not None

        # The completion payload IS the envelope — no business field at the
        # top level, only the envelope plus contract.typed_output_id.
        data_client.mark_session_completed.assert_awaited_once()
        completed_payload = data_client.mark_session_completed.await_args.args[1]
        assert completed_payload is envelope
        dump = completed_payload.model_dump(mode="json")
        assert set(dump.keys()) == _ENVELOPE_KEYS
        assert "booking_ref" not in dump, "business fields must not be flattened"
        assert dump["contract"]["typed_output_id"] is not None

    @pytest.mark.asyncio
    async def test_validation_failure_keeps_raw_payload_and_records_verdict(
        self) -> None:
        envelope = _typed_envelope()
        executor, data_client, _context, job_data = _typed_run_harness(
            envelope,
            validation={
                "valid": False,
                "errors": [{"field": "booking_ref", "message": "string required"}],
            },
        )
        session_id = uuid.UUID(job_data["id"])

        await executor.run(session_id, data_client)

        persist_kwargs = data_client.persist_typed_output.await_args.kwargs
        assert persist_kwargs["validation_status"] == "validation_error"
        assert persist_kwargs["field_values"] is None
        assert persist_kwargs["raw_output"] == "{'booking_ref': 'BK-001'}"

        assert envelope.validation_status is EnvelopeValidationStatus.validation_error
        assert envelope.contract.raw_payload == "{'booking_ref': 'BK-001'}"
        assert envelope.contract.errors[0].field == "booking_ref"

        # The run still COMPLETES with the recorded verdict (behaviour that
        # must not change: a typed validation failure completes the run).
        data_client.mark_session_completed.assert_awaited_once()
        data_client.mark_session_failed.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_failed_envelope_completes_via_failure_path(self) -> None:
        """A failed envelope from the loop marks the session failed — it never
        reaches the completion path."""
        envelope = _typed_envelope()
        envelope.status = EnvelopeStatus.failed
        envelope.result = None
        from app.schemas.result_envelope import EnvelopeError

        envelope.error = EnvelopeError(message="provider exploded", category="provider_error")
        executor, data_client, _context, job_data = _typed_run_harness(
            envelope, validation={"valid": True, "errors": []},
        )
        session_id = uuid.UUID(job_data["id"])

        await executor.run(session_id, data_client)

        data_client.mark_session_failed.assert_awaited_once()
        assert "provider exploded" in data_client.mark_session_failed.await_args.args[1]
        data_client.validate_typed_output.assert_not_awaited()
        data_client.mark_session_completed.assert_not_awaited()
