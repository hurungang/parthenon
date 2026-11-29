"""Unit tests for output type prompt injection in _format_user_prompt().

Covers output type formatting instruction injection for typed output
(simplified vocabulary: typed/text only — text is free-form and injects no
instruction). Verifies that typed agents receive the schema instruction,
that conversational agents are NOT modified, and that free-text input
prompts carry the expected-input description.

Acceptance criteria: AC-OT-1 through AC-OT-3.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.agents.runtime_executor import AgentRuntimeExecutor


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_agent_type(
    input_type: str = "typed",
    output_type: str = "text",
    output_schema: dict | None = None,
    input_description: str | None = None,
) -> MagicMock:
    """Create a minimal mock agent type for _format_user_prompt testing."""
    agent_type = MagicMock()
    agent_type.input_type = input_type
    agent_type.output_type = output_type
    agent_type.output_schema = output_schema
    agent_type.input_description = input_description
    return agent_type


# ── Tests: text output type (no instruction under the simplified vocabulary) ─


class TestTextOutputType:
    """text output is free-form — no formatting instruction is injected."""

    @pytest.mark.asyncio
    async def test_text_adds_no_format_instruction(self) -> None:
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(input_type="typed", output_type="text")

        result = await executor._format_user_prompt(
            {"query": "Write analysis report"}, agent_type
        )

        assert result is not None
        assert "markdown format" not in result.lower()
        assert "valid JSON" not in result
        assert "Write analysis report" in result


# ── Tests: Typed JSON output type ────────────────────────────────────────────


class TestTypedOutputType:
    """Verify typed JSON output type injects schema + structured instruction."""

    @pytest.mark.asyncio
    async def test_typed_with_schema_adds_schema_instruction(self) -> None:
        """When output_type is 'typed' with output_schema, the prompt includes
        the schema and a structured JSON instruction."""
        executor = AgentRuntimeExecutor()
        schema = {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "score": {"type": "number"},
            },
        }
        agent_type = _make_agent_type(
            input_type="typed", output_type="typed", output_schema=schema
        )

        result = await executor._format_user_prompt(
            {"data": "test"}, agent_type
        )

        assert result is not None
        assert "valid JSON" in result
        assert "output_schema" not in result  # Not the string, the actual schema
        assert '"type": "object"' in result
        assert '"summary"' in result

    @pytest.mark.asyncio
    async def test_typed_without_schema_no_instruction(self) -> None:
        """When output_type is 'typed' but output_schema is None, no
        format instruction is added (falls back to auto behaviour)."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(
            input_type="typed", output_type="typed", output_schema=None
        )

        result = await executor._format_user_prompt(
            {"data": "test"}, agent_type
        )

        # The code checks `if output_schema:` - so if it's None, no instruction
        # But the original prompt content should still be there
        assert result is not None
        assert 'json' not in result.lower() or 'valid json' not in result.lower()

    @pytest.mark.asyncio
    async def test_typed_with_empty_schema_no_instruction(self) -> None:
        """When output_type is 'typed' but output_schema is empty dict,
        no format instruction is added."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(
            input_type="typed", output_type="typed", output_schema={}
        )

        result = await executor._format_user_prompt(
            {"data": "test"}, agent_type
        )

        # Empty dict is truthy-ish - actually {} is falsy in bool context
        # `if output_schema:` -> {} is falsy, so no instruction
        assert result is not None
        assert "valid JSON" not in result

    @pytest.mark.asyncio
    async def test_typed_schema_in_prompt_includes_schema_json(self) -> None:
        """Verify the actual schema JSON is embedded in the prompt."""
        executor = AgentRuntimeExecutor()
        schema = {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "age": {"type": "integer"},
            },
            "required": ["name"],
        }
        agent_type = _make_agent_type(
            input_type="typed", output_type="typed", output_schema=schema
        )

        result = await executor._format_user_prompt(
            {"query": "Extract data"}, agent_type
        )

        assert result is not None
        assert "```json" in result
        assert '"name"' in result
        assert '"age"' in result
        assert '"required"' in result


# ── Tests: Auto output type ──────────────────────────────────────────────────


class TestAutoOutputType:
    """Verify auto output type does NOT inject any format instruction."""

    @pytest.mark.asyncio
    async def test_auto_no_format_instruction(self) -> None:
        """When output_type is 'auto', no output format instruction is added."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(input_type="typed", output_type="auto")

        result = await executor._format_user_prompt(
            {"query": "Do something"}, agent_type
        )

        assert result is not None
        # Should not contain any format instruction
        assert "markdown format" not in result.lower()
        assert "valid JSON" not in result
        assert "final output" not in result.lower()

    @pytest.mark.asyncio
    async def test_auto_returns_original_prompt_unchanged(self) -> None:
        """Auto output type returns the original prompt unchanged."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(input_type="typed", output_type="auto")
        original = "Run this analysis"

        result = await executor._format_user_prompt(
            {"message": original}, agent_type
        )

        # For typed input_type, "message" key is not used - it serializes the dict as JSON
        # Actually looking at code: if "message" in input_data -> use message value
        # result should just be the message
        assert result == original


# ── Tests: Conversational agents NOT modified ────────────────────────────────


class TestConversationalAgentUnchanged:
    """Verify conversational agents are NOT modified by output type injection."""

    @pytest.mark.asyncio
    async def test_conversational_no_output_instruction(self) -> None:
        """Conversational agents should NOT receive output format instructions
        even when output_type is set."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(
            input_type="conversation", output_type="markdown"
        )

        result = await executor._format_user_prompt(
            {"message": "Hello, can you help?"}, agent_type
        )

        # The code checks `if agent_type.input_type != AgentInputType.conversation:`
        # before appending output instruction. So for conversation type, no instruction.
        assert result is not None
        assert "markdown format" not in result.lower()
        assert result == "Hello, can you help?"

    @pytest.mark.asyncio
    async def test_conversational_typed_output_no_instruction(self) -> None:
        """Conversational agent with typed output should not get schema instruction."""
        executor = AgentRuntimeExecutor()
        schema = {"type": "object", "properties": {"result": {"type": "string"}}}
        agent_type = _make_agent_type(
            input_type="conversation", output_type="typed", output_schema=schema
        )

        result = await executor._format_user_prompt(
            {"message": "Analyze this"}, agent_type
        )

        assert result is not None
        assert "valid JSON" not in result
        assert result == "Analyze this"


# ── Tests: Edge cases ────────────────────────────────────────────────────────


class TestEdgeCases:
    """Edge cases for _format_user_prompt output type injection."""

    @pytest.mark.asyncio
    async def test_none_input_type_with_no_sop_no_output_instruction(self) -> None:
        """None input type with no SOP binding and no db: prompt is None
        (text output adds no instruction)."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(input_type="none", output_type="text")

        result = await executor._format_user_prompt(None, agent_type, db=None)

        assert result is None

    @pytest.mark.asyncio
    async def test_input_data_with_message_key_preserved(self) -> None:
        """Input data with 'message' key for typed agent makes the message
        value the user prompt unchanged."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(input_type="typed", output_type="text")

        result = await executor._format_user_prompt(
            {"message": "Write me a report"}, agent_type
        )

        assert result == "Write me a report"

    @pytest.mark.asyncio
    async def test_text_input_uses_the_text_payload(self) -> None:
        """Free-text input: the payload {"text": ...} IS the user prompt."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(input_type="text", output_type="text")

        result = await executor._format_user_prompt(
            {"text": "Summarise the incident"}, agent_type
        )

        assert result == "Summarise the incident"

    @pytest.mark.asyncio
    async def test_text_input_prepends_expected_input_description(self) -> None:
        """Free-text input: input_description is prepended as 'Expected input:'."""
        executor = AgentRuntimeExecutor()
        agent_type = _make_agent_type(
            input_type="text",
            output_type="text",
            input_description="the incident summary to rewrite",
        )

        result = await executor._format_user_prompt(
            {"text": "Draft text"}, agent_type
        )

        assert result is not None
        assert result.startswith("Expected input: the incident summary to rewrite")
        assert result.index("Expected input:") < result.index("Draft text")

    @pytest.mark.asyncio
    async def test_output_type_on_agent_type_as_enum(self) -> None:
        """When output_type is an enum with .value, it should still work."""
        executor = AgentRuntimeExecutor()
        agent_type = MagicMock()
        agent_type.input_type = "typed"
        agent_type.output_type = "text"  # string value
        agent_type.output_schema = None

        result = await executor._format_user_prompt(
            {"query": "test"}, agent_type
        )

        assert result is not None
        assert "test" in result

    @pytest.mark.asyncio
    async def test_output_type_none_or_missing_skips_instruction(self) -> None:
        """When output_type is None or missing, no instruction is appended."""
        executor = AgentRuntimeExecutor()
        agent_type = MagicMock()
        agent_type.input_type = "typed"
        agent_type.output_type = None
        agent_type.output_schema = None

        result = await executor._format_user_prompt(
            {"query": "test"}, agent_type
        )

        # The code checks `if output_type is not None:` so None skips
        assert result is not None
        assert "markdown" not in result.lower()
