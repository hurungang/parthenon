"""Centralised registry for all built-in system tools.

This is the **single source of truth** for every system tool.  Adding a new
system tool requires exactly ONE change — add a ``SystemToolRegistry.register()``
call below with all fields populated.  Every consumer derives from this registry:

* LLM tool schemas      → ``SystemToolRegistry.get_all_schemas()``
* CommHub routing       → ``SystemToolRegistry.get_cc_endpoint_map(cc_base)``
* MCP Hub UI / seeding  → ``SystemToolRegistry.get_mcp_hub_entries()`` / ``get_mcp_hub_ids()``
* Skill seeder          → ``SystemToolRegistry.get_skill_definitions()``
* Name validation       → ``SystemToolRegistry.is_system_tool(name)``

No other file should maintain its own list of system tool names, UUIDs, or
CC endpoint paths.  If a consumer needs data not yet exposed by the registry,
add a method here rather than duplicating the list elsewhere.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.resource_types import (
    ResourceTypeManifest,
    RT_AGENT,
    RT_AGENT_CLIENTS,
    RT_AGENT_DATA_TYPES,
    RT_AGENT_SCHEDULES,
    RT_AGENT_SKILLS,
    RT_AGENT_SOPS,
    RT_AGENT_TRAILS,
    RT_API_KEYS,
    RT_INTEGRATION_API_INTEGRATION,
    RT_INTEGRATION_MCP_HUB,
    RT_INTEGRATION_NOTIFICATIONS,
    RT_SYSTEM_DECISION_TOOLS,
    RT_SYSTEM_OBSERVABILITY,
    RT_SYSTEM_PERMISSIONS,
    RT_SYSTEM_SYSTEM_ONE,
    RT_TENANT_IDENTITY_PROVIDERS,
    RT_TENANT_MEMBERS,
    RT_TENANT_SETTINGS,
)

#: Four-underscore separator used in canonical ``server____tool`` names.
TOOL_SEPARATOR = "____"

#: Server slug of the dedicated Control Center management entity.  Management
#: tools surface canonically as ``cc____<bare>`` (FIX-20261101-000319);
#: general tools surface as ``utility____<bare>`` (renamed from ``system____``).
CC_SERVER_SLUG = "cc"
UTILITY_SERVER_SLUG = "utility"

#: Tool categories.  ``management`` tools belong to the dedicated Control
#: Center MCP entity (``cc____`` namespace); ``general`` tools stay in the
#: generic Utility entity (``utility____`` namespace).
TOOL_CATEGORIES = frozenset({"general", "management"})


class SystemTool:
    """Descriptor for a built-in system tool.

    Parameters
    ----------
    name:
        Bare tool name, e.g. ``"save_data"``.
    description:
        Human/LLM-facing description.
    parameters:
        OpenAI function-calling parameter schema.
    cc_endpoint_path:
        Path on the Control Center service that handles this tool call,
        e.g. ``"/api/v1/internal/system-tools/save-data"``.
        CommHub appends this to ``cc_base`` when routing.
    mcp_hub_id:
        Stable UUID used when seeding this tool's row in the ``mcp_tools``
        table.  Must be unique across all system tools and never change once
        the tool has been deployed.
    skill_name:
        Slug of the default platform skill that wraps this tool
        (e.g. ``"save-data"``).  ``None`` means no auto-seeded skill.
    skill_description:
        Short description for the seeded skill.
    skill_instructions:
        Agent-facing instructions for the seeded skill.
    parity:
        Optional ``(resource_type, action)`` tuple.  When set, the tool is a
        *management tool*: an OAuth-authenticated user may only list/call it
        when their permission scope satisfies this exact pair (the same pair
        the equivalent REST endpoint enforces via ``require_permission``).
        Management tools have no delete verb and never carry credentials.
    category:
        ``"general"`` (default) or ``"management"``.  Management-category
        tools surface canonically as ``cc____<bare>`` under the dedicated
        per-tenant Control Center MCP entity; general tools surface as
        ``utility____<bare>`` under the generic Utility entity
        (FIX-20261101-000319).
    """

    def __init__(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any] | None = None,
        *,
        cc_endpoint_path: str,
        mcp_hub_id: uuid.UUID,
        skill_name: str | None = None,
        skill_description: str | None = None,
        skill_instructions: str | None = None,
        parity: tuple[str, str] | None = None,
        category: str = "general",
    ) -> None:
        if not name or not isinstance(name, str):
            raise ValueError("SystemTool name must be a non-empty string")
        if not description or not isinstance(description, str):
            raise ValueError("SystemTool description must be a non-empty string")
        if not cc_endpoint_path:
            raise ValueError("SystemTool cc_endpoint_path must be a non-empty string")
        if category not in TOOL_CATEGORIES:
            raise ValueError(
                f"SystemTool category must be one of {sorted(TOOL_CATEGORIES)}, "
                f"got '{category}'"
            )

        self.name = name
        self.description = description
        self.parameters = parameters or {"type": "object", "properties": {}}
        self.cc_endpoint_path = cc_endpoint_path
        self.mcp_hub_id = mcp_hub_id
        self.skill_name = skill_name
        self.skill_description = skill_description
        self.skill_instructions = skill_instructions
        self.parity = parity
        self.category = category

    @property
    def is_management_tool(self) -> bool:
        """Return ``True`` when this tool carries a permission parity mapping."""
        return self.parity is not None

    @property
    def is_cc_tool(self) -> bool:
        """Return ``True`` when this tool belongs to the ``cc____`` namespace."""
        return self.category == "management"

    @property
    def server_slug(self) -> str:
        """Server slug of the entity this tool belongs to (``cc`` or ``system``)."""
        return CC_SERVER_SLUG if self.category == "management" else UTILITY_SERVER_SLUG

    @property
    def openai_schema(self) -> dict[str, Any]:
        """Return OpenAI function-calling schema for this tool."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    @property
    def canonical_name(self) -> str:
        """Full canonical name — category-aware ``cc____<name>`` / ``utility____<name>``."""
        return f"{self.server_slug}{TOOL_SEPARATOR}{self.name}"


class SystemToolRegistry:
    """Single source of truth for all built-in system tools.

    Tools are registered at module import time via ``SystemToolRegistry.register()``.
    Once registered, all consumers use this class to discover tool names, schemas,
    and routing metadata — no hardcoded constants anywhere.
    """

    _tools: dict[str, SystemTool] = {}

    # ── Registration ────────────────────────────────────────────────────

    @classmethod
    def register(cls, tool: SystemTool) -> None:
        """Register a new system tool.

        Raises ``ValueError`` if a tool with the same name already exists.
        """
        if tool.name in cls._tools:
            raise ValueError(
                f"System tool '{tool.name}' is already registered"
            )
        cls._tools[tool.name] = tool

    @classmethod
    def registered_count(cls) -> int:
        return len(cls._tools)

    # ── Lookup ──────────────────────────────────────────────────────────

    @classmethod
    def get(cls, name: str) -> SystemTool | None:
        """Look up a ``SystemTool`` by its bare name (e.g. ``"save_result"``)."""
        return cls._tools.get(name)

    @classmethod
    def get_names(cls) -> frozenset[str]:
        """Return all registered bare system tool names."""
        return frozenset(cls._tools.keys())

    @classmethod
    def get_all_schemas(cls) -> list[dict[str, Any]]:
        """Return OpenAI function-calling schemas for every registered tool.

        This is the canonical source for LLM tool definitions — both the
        Control Centre context builder and the Agent Runtime tool loader
        use this method.
        """
        return [tool.openai_schema for tool in cls._tools.values()]

    @classmethod
    def get_schema(cls, name: str) -> dict[str, Any] | None:
        """Return the OpenAI function-calling schema for one tool by bare name."""
        tool = cls._tools.get(name)
        return tool.openai_schema if tool else None

    # ── Consumer-facing derivation helpers ──────────────────────────────

    @classmethod
    def get_cc_endpoint_map(cls, cc_base: str) -> dict[str, str]:
        """Return ``{bare_name: full_cc_url}`` for CommHub ``endpoint_map`` routing.

        ``cc_base`` should be the Control Center base URL without a trailing
        slash, e.g. ``"http://localhost:8000"``.
        """
        base = cc_base.rstrip("/")
        return {
            name: f"{base}{tool.cc_endpoint_path}"
            for name, tool in cls._tools.items()
        }

    @classmethod
    def get_mcp_hub_entries(cls) -> list[dict[str, Any]]:
        """Return data dicts for building McpToolRead objects and DB seeding.

        GENERAL tools only — management-category tools are NOT auto-seeded
        into the generic System entity; they belong to the dedicated
        Control Center entity (see :meth:`get_cc_mcp_hub_entries`).

        Each dict contains ``id``, ``name`` (canonical ``utility____<bare>``),
        ``original_name``, ``description``, and ``input_schema``.
        Consumers use these to build framework-specific objects without
        importing this module's dependencies.
        """
        return [
            {
                "id": tool.mcp_hub_id,
                "name": f"{UTILITY_SERVER_SLUG}{TOOL_SEPARATOR}{tool.name}",
                "original_name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters,
            }
            for tool in cls._tools.values()
            if tool.category == "general"
        ]

    @classmethod
    def get_cc_mcp_hub_entries(cls) -> list[dict[str, Any]]:
        """Return data dicts for the Control Center MCP entity's tools.

        Management-category tools only (every registered management execution
        tool plus the management meta tools), canonical ``cc____<bare>`` names.
        Used by the assistant seeder to provision the per-tenant "Control
        Center" McpServer + McpTool rows (FIX-20261101-000319).
        """
        return [
            {
                "id": tool.mcp_hub_id,
                "name": f"{CC_SERVER_SLUG}{TOOL_SEPARATOR}{tool.name}",
                "original_name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters,
            }
            for tool in cls._tools.values()
            if tool.category == "management"
        ]

    @classmethod
    def get_mcp_hub_ids(cls) -> set[uuid.UUID]:
        """Return the set of all system tool UUIDs.

        Used to populate ``SYSTEM_TOOL_IDS`` in ``mcp_hub.py`` for
        request validation without hardcoding UUIDs in that file.
        """
        return {tool.mcp_hub_id for tool in cls._tools.values()}

    @classmethod
    def get_skill_definitions(cls) -> list[dict[str, Any]]:
        """Return a list of skill definition dicts for ``SkillSeeder``.

        Only tools with a non-``None`` ``skill_name`` produce an entry.
        Format matches ``SkillSeeder._DEFAULT_SKILLS``:
        ``{name, description, instructions, tool_names}``.
        """
        return [
            {
                "name": tool.skill_name,
                "description": tool.skill_description,
                "instructions": tool.skill_instructions,
                "tool_names": [tool.name],
            }
            for tool in cls._tools.values()
            if tool.skill_name is not None
        ]

    @classmethod
    def is_management_tool(cls, name: str) -> bool:
        """Return ``True`` when *name* refers to a registered management tool.

        Accepts the bare name, the canonical ``cc____<bare>`` form, or the
        legacy ``system____<bare>`` form.
        """
        bare = name
        for prefix in (
            CC_SERVER_SLUG + TOOL_SEPARATOR,
            UTILITY_SERVER_SLUG + TOOL_SEPARATOR,
        ):
            if name.startswith(prefix):
                bare = name[len(prefix):]
                break
        tool = cls._tools.get(bare)
        return tool is not None and tool.is_management_tool

    @classmethod
    def is_cc_tool(cls, name: str) -> bool:
        """Return ``True`` when *name* refers to a ``cc____``-namespaced tool.

        Only management-category tools qualify; a ``cc____`` prefix over a
        general tool (or unknown name) is ``False``.
        """
        prefix = CC_SERVER_SLUG + TOOL_SEPARATOR
        if name.startswith(prefix):
            tool = cls._tools.get(name[len(prefix):])
            return tool is not None and tool.category == "management"
        return False

    @classmethod
    def get_parity_map(cls) -> dict[str, tuple[str, str]]:
        """Return ``{bare_name: (resource_type, action)}`` for management tools.

        This is the single source of truth for the management-tool →
        permission parity: every entry equals the matching REST endpoint's
        ``require_permission`` arguments (verified against skills.py, sops.py,
        agents.py, scheduling.py, data_types.py, mcp_hub.py).  No delete verb
        exists.
        """
        return {
            name: tool.parity
            for name, tool in cls._tools.items()
            if tool.parity is not None
        }

    @classmethod
    def get_management_tool_names(cls) -> frozenset[str]:
        """Return the bare names of every registered management tool."""
        return frozenset(cls.get_parity_map().keys())

    # ── Name parsing & routing helpers ──────────────────────────────────

    @classmethod
    def is_system_tool(cls, name: str) -> bool:
        """Return ``True`` if *name* refers to a registered built-in tool.

        Accepts all supported naming formats (both namespaces — used for
        ROUTING decisions, not for canonical display):
        - Canonical ``utility____save_result`` / ``cc____create_skill``
        - Bare ``save_result`` / ``create_skill``
        """
        if name in cls._tools:
            return True
        for prefix in (
            UTILITY_SERVER_SLUG + TOOL_SEPARATOR,
            CC_SERVER_SLUG + TOOL_SEPARATOR,
        ):
            if name.startswith(prefix):
                return name[len(prefix):] in cls._tools
        return False

    @classmethod
    def parse_name(cls, name: str) -> tuple[str, str] | None:
        """Parse a tool name into ``(server, bare_tool)``.

        Returns the CATEGORY-AWARE server slug (``"cc"`` for management
        tools, ``"utility"`` for general tools) if the name refers to a
        registered built-in tool in any supported format, or ``None``
        otherwise.
        """
        if TOOL_SEPARATOR in name:
            parts = name.split(TOOL_SEPARATOR)
            if len(parts) == 2 and parts[0] in (UTILITY_SERVER_SLUG, CC_SERVER_SLUG):
                if parts[1] in cls._tools:
                    # Category-aware: a utility____ prefix over a management
                    # tool canonicalizes to cc (legacy tolerance).
                    tool = cls._tools[parts[1]]
                    return (tool.server_slug, parts[1])
        if name in cls._tools:
            return (cls._tools[name].server_slug, name)
        return None

    @classmethod
    def canonicalize_name(cls, name: str) -> str | None:
        """Convert *name* to its canonical category-aware ``server____<bare>`` form.

        Management tools → ``cc____<bare>``; general tools → ``utility____<bare>``.
        Returns ``None`` for names that do not match any registered tool.
        """
        parsed = cls.parse_name(name)
        if parsed is None:
            return None
        return f"{parsed[0]}{TOOL_SEPARATOR}{parsed[1]}"


# ═══════════════════════════════════════════════════════════════════════════
# Built-in system tool registration
# ═══════════════════════════════════════════════════════════════════════════
#
# To add a new system tool:
#   1. Add a SystemToolRegistry.register(SystemTool(...)) call below.
#   2. Add the corresponding CC handler in
#      backend/app/api/v1/internal/system_tools.py.
#   3. Add the corresponding LangChain tool class in
#      backend/app/services/agents/langchain_system_tools.py.
#
# Everything else (CommHub routing, MCP Hub UI, skill seeding, name
# validation) is derived automatically from this registry.
#
# NOTE: save_result is intentionally absent — retired in favour of save_data.
#
# UUID allocation (never reuse or change a deployed UUID):
#   00000000-0000-0000-0000-000000000001  → System server
#   00000000-0000-0000-0000-000000000002  → save_data  (was save_result)
#   00000000-0000-0000-0000-000000000003  → send_notification
#   00000000-0000-0000-0000-000000000004  → get_recipient_group
#   00000000-0000-0000-0000-000000000005  → human_intervene
#   00000000-0000-0000-0000-000000000006  → get_data
#   00000000-0000-0000-0000-000000000007  → get_output
#   00000000-0000-0000-0000-000000000008  → query_result

SystemToolRegistry.register(SystemTool(
    name="send_notification",
    description="Send a notification to a recipient group via configured channels",
    parameters={
        "type": "object",
        "properties": {
            "group_slug": {"type": "string", "description": "Slug of the recipient group"},
            "channel": {
                "type": "string",
                "description": "Optional channel selector within the recipient group (name, type, or ID).",
            },
            "subject": {"type": "string", "description": "Notification subject / title"},
            "body": {"type": "string", "description": "Notification body content"},
            "priority": {
                "type": "string",
                "enum": ["low", "normal", "high"],
                "description": "Notification priority level",
            },
        },
        "required": ["group_slug", "body"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/send-notification",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
    skill_name="send-notification",
    skill_description="Dispatches notifications through configured channel integrations.",
    skill_instructions=(
        "Use this skill to dispatch a notification through one of the configured "
        "channel integrations (email, Slack, webhook, etc.). Specify the channel "
        "and message payload. Ensure the channel is active before invoking."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="get_recipient_group",
    description="Get information about a notification recipient group",
    parameters={
        "type": "object",
        "properties": {
            "group_slug": {"type": "string", "description": "Slug of the recipient group to query"},
        },
        "required": ["group_slug"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-recipient-group",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000004"),
    skill_name="get-recipient-group",
    skill_description="Retrieves information about notification recipient groups.",
    skill_instructions=(
        "Use this skill to retrieve details about a notification recipient group, "
        "including which channels are configured and their recipient properties. "
        "Call this before sending notifications to verify the group exists."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="human_intervene",
    description=(
        "Request human intervention during agent execution. "
        "Call this when you need approval, a choice between options, or "
        "text input from a human operator. Execution will suspend until "
        "the human responds."
    ),
    parameters={
        "type": "object",
        "properties": {
            "reason": {"type": "string", "description": "Explanation of why human input is needed"},
            "intervention_type": {
                "type": "string",
                "enum": ["approval", "choice", "text"],
                "description": "Type of intervention needed",
            },
            "choices": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Available options when intervention_type is 'choice'",
            },
            "prompt": {
                "type": "string",
                "description": "Descriptive prompt when intervention_type is 'text'",
            },
        },
        "required": ["reason", "intervention_type"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/human-intervene",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000005"),
    skill_name="human-intervene",
    skill_description="Creates a human-in-the-loop intervention request for operator approval, choice selection, or text input.",
    skill_instructions=(
        "Use this skill when the agent needs human input to proceed. "
        "Specify the intervention type (approval, choice, or text), the reason "
        "for the intervention, and optional choices for choice-type interventions. "
        "The agent will pause execution until an operator responds."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="query_result",
    description=(
        "Query past typed agent outputs by data type name. "
        "Returns a list of typed results conforming to the requested schema."
    ),
    parameters={
        "type": "object",
        "properties": {
            "data_type_name": {
                "type": "string",
                "description": "Name or slug of the data type to query (e.g. 'incident_report')",
            },
            "filters": {
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "description": "ISO-8601 start date"},
                    "date_to": {"type": "string", "description": "ISO-8601 end date"},
                    "field_filters": {
                        "type": "object",
                        "description": "Key-value pairs to filter by field values",
                        "additionalProperties": True,
                    },
                },
                "description": "Optional filters to narrow results",
            },
        },
        "required": ["data_type_name"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/query-result",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000008"),
    skill_name="query-result",
    skill_description="Queries past typed agent outputs by data type.",
    skill_instructions=(
        "Use this skill to retrieve and analyze past typed outputs produced by "
        "agents for a given data type. Provide the data type name and optional "
        "date or field filters to narrow the results."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="save_data",
    description=(
        "Save named intermediate data during execution for later retrieval. "
        "Use this to persist any structured data produced during the task "
        "under a descriptive name. Can be called multiple times per session."
    ),
    parameters={
        "type": "object",
        "properties": {
            "data_name": {"type": "string", "description": "Name key for this data item"},
            "data_value": {"type": "object", "description": "JSON-serialisable value to store"},
            "data_type": {"type": "string", "description": "Value type hint (default 'json')"},
        },
        "required": ["data_name", "data_value"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/save-data",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
    skill_name="save-data",
    skill_description="Persists named intermediate data produced during agent execution.",
    skill_instructions=(
        "Use this skill to save any structured intermediate data produced during "
        "the task under a descriptive name. You can save multiple different data "
        "items in a single session. Data is retrievable via the get-data skill."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="get_data",
    description=(
        "Retrieve previously saved named data. "
        "At least one of data_name, agent_type_id, or session_id must be provided."
    ),
    parameters={
        "type": "object",
        "properties": {
            "data_name": {"type": "string", "description": "Filter by data name"},
            "agent_type_id": {"type": "string", "description": "Filter by agent type ID"},
            "session_id": {"type": "string", "description": "Filter by session ID"},
            "limit": {"type": "integer", "description": "Maximum records to return (default 50)"},
        },
        "required": [],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-data",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000006"),
    skill_name="get-data",
    skill_description="Retrieves named intermediate data saved in previous or current sessions.",
    skill_instructions=(
        "Use this skill to retrieve data previously saved with the save-data skill. "
        "Filter by data_name, agent_type_id, or session_id. At least one filter is required. "
        "Use this to enable cross-session data analysis and agent memory patterns."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="get_output",
    description=(
        "Retrieve typed agent output records. "
        "All filters are optional. Results are ordered newest first."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "Filter by agent type ID"},
            "session_id": {"type": "string", "description": "Filter by session ID"},
            "date_from": {"type": "string", "description": "ISO date string — include records on or after"},
            "date_to": {"type": "string", "description": "ISO date string — include records on or before"},
            "limit": {"type": "integer", "description": "Maximum records to return (default 50)"},
        },
        "required": [],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-output",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000007"),
    skill_name="get-output",
    skill_description="Retrieves typed agent output records from previous sessions.",
    skill_instructions=(
        "Use this skill to retrieve final typed outputs produced by agent sessions. "
        "Filter by agent_type_id, session_id, or date range to scope the query. "
        "Use this to build cross-session analysis, reports, or data pipelines."
    ),
))


# ── Optimization system tools (Optimize & Verify command-driven agent) ──────
#
# These power the "Optimize & Verify" command: a side execution of the agent
# authors the workflow composition through these tools. They are standard
# system tools (routed by Communication Hub to the CC handlers in
# backend/app/api/v1/internal/optimization_tools.py). No auto-seeded skills —
# they are invoked directly by the command mission.
#
# UUID allocation (continue the reserved system-tool block):
#   00000000-0000-0000-0000-000000000009  → get_implementation_plan
#   00000000-0000-0000-0000-000000000010  → get_optimized_implementation_plan
#   00000000-0000-0000-0000-000000000011  → generate_optimized_plan
#   00000000-0000-0000-0000-000000000012  → generate_script
#   00000000-0000-0000-0000-000000000013  → execute_script
#   00000000-0000-0000-0000-000000000014  → list_scripts
#   00000000-0000-0000-0000-000000000015  → get_script
#   (00000000-0000-0000-0000-000000000016 retired — record_verification)

SystemToolRegistry.register(SystemTool(
    name="get_implementation_plan",
    description=(
        "Read the base (high-level) implementation plan steps for an agent "
        "type. Returns the ordered step list the workflow must perform."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
        },
        "required": ["agent_type_id"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-implementation-plan",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000009"),
))

SystemToolRegistry.register(SystemTool(
    name="get_optimized_implementation_plan",
    description=(
        "Read the current optimized implementation plan for an agent type: "
        "authored steps, script ids, verification log, feedback comments, "
        "status and the fully_scripted mark."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
        },
        "required": ["agent_type_id"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-optimized-implementation-plan",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000010"),
))

SystemToolRegistry.register(SystemTool(
    name="generate_optimized_plan",
    description=(
        "Upsert the optimized implementation plan and associate/promote the "
        "authored script versions. Provide steps (each with python_source and "
        "optional script_version_id; a sub-step may set `parent_order` to the "
        "`order` of its parent step so the plan renders as a tree; use "
        "`sop_invocation`/`skill_invocation`/`tool_call` only when the step "
        "invokes an existing SOP/skill/tool, otherwise `processing`), "
        "fully_scripted, output_mode, output_template, and status. Each step "
        "may declare `input_contract` / `output_contract` ({result_type: "
        "text|markdown|json|typed, data_type_id when typed}) — the final "
        "step's output contract must match the agent's declared output "
        "contract. fully_scripted is accepted ONLY when every step and "
        "delegated hand-off boundary is typed/json (a text/markdown boundary "
        "is an LLM semantic bridge and rejects the claim by name — resubmit "
        "with fully_scripted=false). Invalid or inconsistent contracts are "
        "rejected with a correctable error and nothing is persisted."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
            "steps": {"type": "array", "description": "The authored composition steps (each may declare input_contract/output_contract)"},
            "fully_scripted": {"type": "boolean", "description": "Zero-LLM end-to-end script? Only when every boundary is typed/json — plan validation is the binding authority."},
            "output_mode": {"type": "string", "description": "deterministic | llm_render"},
            "output_template": {"type": "string", "description": "Optional output template"},
            "status": {"type": "string", "description": "ready | failed | needs_feedback"},
        },
        "required": ["agent_type_id", "steps"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/generate-optimized-plan",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000011"),
))

SystemToolRegistry.register(SystemTool(
    name="generate_script",
    description=(
        "Sandbox-compile validate then save a draft script version for an "
        "agent type. Returns the version id; rejected (unsafe/broken) source "
        "returns a reason you must fix and retry. The script must return "
        "{'result': <value matching the agent's declared output contract>}."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
            "name": {"type": "string", "description": "Script definition name"},
            "description": {"type": "string", "description": "Short description"},
            "python_source": {"type": "string", "description": "Sandboxed Python defining run(context, tools)"},
        },
        "required": ["agent_type_id", "name", "python_source"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/generate-script",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000012"),
))

SystemToolRegistry.register(SystemTool(
    name="execute_script",
    description=(
        "Iteration saver: combine MULTIPLE associated tool calls plus "
        "intermediate computation into ONE sandboxed script, so a chain that "
        "would cost several LLM iterations costs one. Use it only when the "
        "workflow is script-feasible (deterministic data flow between calls) "
        "and the request warrants it. Inside the sandbox, `tools` is available "
        "to call YOUR associated MCP tools by their names — the facade exposes "
        "exactly the tools associated with you. Define run(context, tools), "
        "which must return {'result': <value matching the agent's declared "
        "output contract>}. Do NOT use it for a single tool call or a "
        "purely conversational answer — call those tools directly / reply "
        "directly. Verification use (REPLAY-ONLY, the verification primitive "
        "for optimization): `execute_script` validates "
        "a script by replaying the reference execution's exact `input` and its "
        "recorded `tool_calls` responses (from `get_execution_log`) in the real "
        "sandbox. It NEVER calls live MCP tools and NEVER changes data. The "
        "replayed result is also checked against the agent's declared output "
        "contract — a mismatch returns a structured validation_error with the "
        "contract mismatches to fix. Pass "
        "inline `python_source` (or a saved `script_version_id`); a script that "
        "runs here runs at serving time. When no recorded tool data exists the "
        "tool returns a validation_error instead of executing."
    ),
    parameters={
        "type": "object",
        "properties": {
            "python_source": {"type": "string", "description": "Sandboxed Python defining run(context, tools) — call your associated MCP tools via `tools.<name>(...)`, do intermediate computation, and return a dict (often one derived field from the last call's result)"},
            "script_version_id": {"type": "string", "description": "A saved script version id to run (alternative to python_source)"},
            "input": {"type": "object", "description": "Input context dict for run(context, tools) — must use the agent's exact input keys"},
            "reference_session_id": {"type": "string", "description": "Optional: replay this reference execution instead of the latest successful one"},
        },
        "required": [],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/execute-script",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000013"),
))

SystemToolRegistry.register(SystemTool(
    name="list_scripts",
    description=(
        "List authored script definitions and their current version (with "
        "python_source and lifecycle) for an agent type, for reuse or repair."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
        },
        "required": ["agent_type_id"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/list-scripts",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000014"),
))

SystemToolRegistry.register(SystemTool(
    name="get_script",
    description=(
        "Return one authored script definition (with python_source and "
        "lifecycle) by name or definition id for an agent type."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
            "name": {"type": "string", "description": "Script definition name"},
            "definition_id": {"type": "string", "description": "Script definition id"},
        },
        "required": ["agent_type_id"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-script",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000015"),
))

SystemToolRegistry.register(SystemTool(
    name="get_scripts",
    description=(
        "Self-reflection: read the agent's OWN script definitions — versions, "
        "python_source, sandbox validation status and lifecycle — to assess "
        "the current state before authoring or re-authoring scripts."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
        },
        "required": ["agent_type_id"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-scripts",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000017"),
))

SystemToolRegistry.register(SystemTool(
    name="get_execution_log",
    description=(
        "Self-reflection: list the agent's recent normal executions and return "
        "the TEXT LOG of the latest successful (completed) execution, plus "
        "that execution's actual `input`, the agent's typed `input_schema`, "
        "its `tool_calls` (recorded tool name + arguments + response), its "
        "`reference_result` (the actual result payload with its declared "
        "result_type and validation status), and the agent's `contract` "
        "(declared result type, resolved input/output schemas, per-boundary "
        "scriptability: typed/json boundaries are scriptable, text/markdown "
        "boundaries are LLM semantic bridges). Use the "
        "returned `input` keys/values EXACTLY as the script `context` and pass "
        "it as `execute_script`'s `input` — do not invent or rename input "
        "fields. Reason from `reference_result` and `contract` rather than "
        "assuming the final format. `execute_script` replays ONLY these "
        "recorded responses; a tool "
        "call that is not in `tool_calls` cannot be verified. The current "
        "optimization run and other optimization side-runs are excluded. Pass "
        "`session_id` to read a specific execution's log instead."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {"type": "string", "description": "The target agent type id"},
            "session_id": {
                "type": "string",
                "description": (
                    "Optional: read this specific execution's log instead of "
                    "the latest successful execution."
                ),
            },
            "limit": {
                "type": "integer",
                "description": "Max log lines for the selected execution (default 100, max 500)",
            },
            "executions_limit": {
                "type": "integer",
                "description": "Max recent executions to list (default 10, max 50)",
            },
        },
        "required": ["agent_type_id"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/get-execution-log",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000018"),
))


# ``request_live_test`` — the ONLY path by which an optimization conversation
# may ask to contact a real integration. Available only inside an optimization
# conversation (gated like the authoring tools). A live test runs the SCRIPT
# end-to-end in one go — MCP tools are assumed to work — so the request names a
# SAVED script version (never a per-tool list); the tool-call preview shown to
# the operator is derived from that script's own source.
# UUID allocation (continue the reserved system-tool block):
#   00000000-0000-0000-0000-000000000059  → request_live_test
SystemToolRegistry.register(SystemTool(
    name="request_live_test",
    description=(
        "Request ONE operator-approved live run of a SCRIPT you already saved. "
        "A live test runs the whole script end-to-end against live MCP tools — "
        "it is NOT a per-tool test, and MCP tools are assumed to work. Use it "
        "when replay verification cannot prove the script, OR when the operator "
        "explicitly asks for a live verification — do not refuse an explicit "
        "request solely because replay passed. Save it first with "
        "`generate_script`, then pass the returned `version_id` as "
        "`script_version_id` plus the reason live data is needed. The operator "
        "must approve; the script runs once, as this agent, and never "
        "automatically. The approval card's tool-call preview is derived from "
        "your script's `tools.call(...)` lines — you do not list operations. "
        "Never request a live test for an individual tool or an unsaved draft, "
        "never repeat an earlier approval, and never ask for a fan-out or a "
        "session-long live mode. Never include credentials, tokens, passwords "
        "or secrets. Replay (`execute_script`) remains the default and never "
        "contacts a live integration."
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent_type_id": {
                "type": "string",
                "description": "The subject agent type id (this conversation's agent)",
            },
            "script_version_id": {
                "type": "string",
                "description": (
                    "The SAVED script version to run (the `version_id` returned "
                    "by `generate_script`). The whole script runs once."
                ),
            },
            "reason": {
                "type": "string",
                "description": (
                    "Why replay cannot prove this script — what the reference "
                    "execution is missing."
                ),
            },
        },
        "required": ["agent_type_id", "script_version_id", "reason"],
    },
    cc_endpoint_path="/api/v1/internal/system-tools/request-live-test",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000059"),
))


# ═══════════════════════════════════════════════════════════════════════════
# Skill dispatcher tools (Phase 9 — skill-scoped lazy tool loading,
# unified-agent-io-contract operator amendment).  These are ALWAYS in the
# agent toolset (exempt from lazy hiding): the agent context preloads only
# skill summaries; ``load_skill`` fetches a skill's full instructions plus
# the schemas of its bound tools, and ``use_skill_tool`` invokes one tool of a
# LOADED skill.  Visibility/permission is structural: CC re-validates the
# skill binding, tool membership and argument schema per invocation.
#
# UUID allocation (continue the reserved system-tool block):
#   00000000-0000-0000-0000-000000000060  → load_skill
#   00000000-0000-0000-0000-000000000061  → use_skill_tool
SystemToolRegistry.register(SystemTool(
    name="load_skill",
    description=(
        "Load a skill's FULL instructions plus the schemas of the tools it "
        "binds. Your context lists your available skills as short summaries "
        "only — call this before using any skill's tools. Pass the skill "
        "name exactly as listed."
    ),
    parameters={
        "type": "object",
        "properties": {
            "skill": {"type": "string", "description": "Name of the skill to load"},
        },
        "required": ["skill"],
    },
    cc_endpoint_path="/api/v1/internal/skills/load",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000060"),
))

SystemToolRegistry.register(SystemTool(
    name="use_skill_tool",
    description=(
        "Invoke ONE tool bound to a skill you have loaded with load_skill. "
        "Skill-bound tools are NOT in your toolset until their skill is "
        "loaded — pass the skill name, the exact tool name listed by that "
        "skill, and the tool arguments. Control Center re-validates the "
        "skill binding, tool membership and the argument schema on every "
        "call."
    ),
    parameters={
        "type": "object",
        "properties": {
            "skill": {
                "type": "string",
                "description": "Name of the skill you loaded with load_skill",
            },
            "tool": {
                "type": "string",
                "description": (
                    "Bound tool name, exactly as listed by load_skill for "
                    "that skill"
                ),
            },
            "arguments": {
                "type": "object",
                "description": "Arguments object for the tool call",
            },
        },
        "required": ["skill", "tool", "arguments"],
    },
    cc_endpoint_path="/api/v1/internal/skills/invoke-tool",
    mcp_hub_id=uuid.UUID("00000000-0000-0000-0000-000000000061"),
))


#: Bare names of the always-available skill dispatcher tools. They are exempt
#: from the lazy-hiding rule (no skill binding of their own) and stay
#: available on optimization runs and command runs alike.
SKILL_DISPATCHER_TOOL_NAMES: frozenset[str] = frozenset(
    {"load_skill", "use_skill_tool"}
)


# ═══════════════════════════════════════════════════════════════════════════
# Management tools — Control Center Assistant
# ═══════════════════════════════════════════════════════════════════════════
#
# These tools expose tenant-scoped management operations across the Agents,
# Integrations, System and Tenant Admin families as OAuth-authenticated MCP
# tools on the Communication Hub MCP protocol server.  Each tool carries its
# **parity** ``(resource_type, action)`` — the exact pair the equivalent REST
# endpoint enforces via ``require_permission``.  No delete verb is registered.
#
# The single source of truth for the parity map is ``SystemToolRegistry
# .get_parity_map()`` — the tool registry is the only place tool names, UUIDs,
# CC endpoint paths, and parity permissions are declared.
#
# UUID allocation (continue the reserved system-tool block, decimal):
#   00000000-0000-0000-0000-000000000019 .. 00000000-0000-0000-0000-000000000054
#   00000000-0000-0000-0000-000000000059 .. 00000000-0000-0000-0000-000000000062
#   00000000-0000-0000-0000-000000000063 .. 00000000-0000-0000-0000-000000000123
#   (055..058 are reserved for the always-loaded meta tools below)

# ── Family model ────────────────────────────────────────────────────────────
#
# Each management family is ONE declarative record.  Everything downstream —
# the registered tool names, ``mcp_hub_id`` allocation, the parity map, the
# per-tenant ``cc`` tool mirrors, the management-skill bindings and the meta
# catalogue — derives from this table.  No consumer may keep its own list.
#
# Verb vocabulary: ``create`` / ``update`` / ``list`` / ``get`` plus the
# non-destructive state verb ``revoke``.  **There is no delete verb** — no
# family may declare one and none is ever registered.
#
# A family declares only the verbs its REST surface actually offers
# (``verbs``), so read-only observation families register ``list``/``get``
# only and therefore expose no write path at all.  Reads normally carry the
# ``read`` action; the two families whose REST route guards even its list with
# ``manage`` (MCP sessions, agent API keys) declare ``read_action="manage"``
# so the assistant is never LOOSER than REST.
#
# Nested families declare a ``parent`` descriptor naming the parent family and
# the arguments a child tools accepts to identify it; dispatch resolves that
# reference id-or-name inside the session tenant before any child write.

#: Every verb the management toolset may declare (never ``delete``).
_MANAGEMENT_VERBS: frozenset[str] = frozenset(
    {"create", "update", "list", "get", "revoke"}
)

#: The only verbs a read-only observation family may declare.
_READ_ONLY_VERBS: frozenset[str] = frozenset({"list", "get"})

#: The single non-destructive state-transition verb prefix (never a delete).
_REVOKE_VERB: str = "revoke"

#: Canonical registration order of the verbs WITHIN one family.  This is the
#: original four-verb order plus ``revoke`` last, so every tool that was
#: deployed before this table grew keeps its ``mcp_hub_id`` byte-for-byte.
_VERB_REGISTRATION_ORDER: tuple[str, ...] = (
    "create",
    "update",
    "list",
    "get",
    _REVOKE_VERB,
)


@dataclass(frozen=True)
class _ParentScope:
    """Parent-scope declaration for a nested (child) management family.

    ``family`` is the parent family's singular name (e.g. ``mcp_server``);
    ``reference_fields`` are the argument names a child tool accepts to
    identify that parent (a UUID or the parent's exact name, resolved inside
    the session tenant).
    """

    family: str
    reference_fields: tuple[str, ...]

    @property
    def display(self) -> str:
        """Human-readable parent name used in descriptions."""
        return self.family.replace("_", " ")


@dataclass(frozen=True)
class _ManagementFamilySpec:
    """One declarative management resource family.

    Parameters
    ----------
    singular / plural:
        Tool-name stems — ``create_<singular>`` / ``list_<plural>``.
    resource_type / create_action / update_action:
        The REST parity pair for writes (``update_action`` also carries the
        ``revoke`` verb — a state change, never a delete).
    verbs:
        The exact verb subset this family registers.
    read_action:
        The parity action for reads (default ``read``); ``manage`` for the two
        families whose REST route guards even its list with ``manage``.
    read_only:
        Marks an observation family (list/get only).
    parent:
        Optional parent-scope descriptor for nested child families.
    """

    singular: str
    plural: str
    resource_type: str
    create_action: str
    update_action: str
    verbs: frozenset[str]
    read_action: str = "read"
    read_only: bool = False
    parent: _ParentScope | None = None

    def __post_init__(self) -> None:
        unknown = self.verbs - _MANAGEMENT_VERBS
        if unknown:
            raise ValueError(
                f"Management family {self.singular!r} declares unknown verbs "
                f"{sorted(unknown)}; allowed: {sorted(_MANAGEMENT_VERBS)}"
            )
        if self.read_only and not self.verbs <= _READ_ONLY_VERBS:
            raise ValueError(
                f"Read-only family {self.singular!r} may only declare "
                f"{sorted(_READ_ONLY_VERBS)}, got {sorted(self.verbs)}"
            )
        if self.read_only and self.parent is not None:
            # Read-only families may still be filtered by a parent reference
            # (see their ``filters``); a hard parent SCOPE implies a child
            # write path, which a read-only family never has.
            raise ValueError(
                f"Read-only family {self.singular!r} cannot declare a parent scope"
            )


def _spec(
    singular: str,
    plural: str,
    resource_type: str,
    *,
    create_action: str = "create",
    update_action: str = "update",
    verbs: tuple[str, ...] = ("create", "update", "list", "get"),
    read_action: str = "read",
    read_only: bool = False,
    parent: _ParentScope | None = None,
) -> _ManagementFamilySpec:
    """Build one :class:`_ManagementFamilySpec` from a compact declaration."""
    return _ManagementFamilySpec(
        singular=singular,
        plural=plural,
        resource_type=resource_type,
        create_action=create_action,
        update_action=update_action,
        verbs=frozenset(verbs),
        read_action=read_action,
        read_only=read_only,
        parent=parent,
    )


_PARENT_MCP_SERVER = _ParentScope(
    family="mcp_server", reference_fields=("server_id", "server")
)
_PARENT_DECISION_MODEL_PROVIDER = _ParentScope(
    family="decision_model_provider", reference_fields=("provider_id", "provider")
)
_PARENT_USER_ROLE = _ParentScope(
    family="user_role", reference_fields=("role_id", "role")
)
_PARENT_TENANT = _ParentScope(family="tenant", reference_fields=())
_PARENT_API_INTEGRATION = _ParentScope(
    family="api_integration", reference_fields=("integration_id", "integration")
)

#: The family table — the single source of truth for the management toolset.
#: The first ten families are the original Agents-menu set; their order and
#: values are unchanged so every deployed tool id stays byte-identical.
_MANAGEMENT_RESOURCES: tuple[_ManagementFamilySpec, ...] = (
    _spec("skill", "skills", RT_AGENT_SKILLS, create_action="create", update_action="update"),
    _spec("sop", "sops", RT_AGENT_SOPS, create_action="manage", update_action="manage"),
    _spec("agent_type", "agent_types", RT_AGENT),
    _spec("agent_role", "agent_roles", RT_AGENT),
    _spec("agent_identity", "agent_identities", RT_AGENT),
    _spec("model_config", "model_configs", RT_AGENT),
    _spec("schedule", "schedules", RT_AGENT_SCHEDULES),
    _spec("data_type", "data_types", RT_AGENT_DATA_TYPES),
    _spec("mcp_server", "mcp_servers", RT_INTEGRATION_MCP_HUB),
    # Decision tools live in the Agents menu alongside agents/skills and are
    # consumed through the same skill → role → agent model. They were added
    # after the meta-tool block; their reserved ids continue at 059.
    _spec("decision_tool", "decision_tools", RT_SYSTEM_DECISION_TOOLS),
    # ── Integrations: notifications ────────────────────────────────────────
    _spec(
        "notification_channel",
        "notification_channels",
        RT_INTEGRATION_NOTIFICATIONS,
        create_action="manage",
        update_action="manage",
    ),
    # NOTE: the bare ``recipient_group`` stems are already taken by the
    # agent-facing ``get_recipient_group`` general system tool, so the
    # management family carries the ``notification_`` prefix to keep every
    # tool name unique without renaming a deployed tool.
    _spec(
        "notification_recipient_group",
        "notification_recipient_groups",
        RT_INTEGRATION_NOTIFICATIONS,
        create_action="manage",
        update_action="manage",
    ),
    _spec(
        "notification_log",
        "notification_logs",
        RT_INTEGRATION_NOTIFICATIONS,
        create_action="manage",
        update_action="manage",
        verbs=("list", "get"),
        read_only=True,
    ),
    # ── Integrations: MCP hub ──────────────────────────────────────────────
    # REST guards session reads with `manage` too — mirror it, never relax it.
    _spec(
        "mcp_session",
        "mcp_sessions",
        RT_INTEGRATION_MCP_HUB,
        create_action="manage",
        update_action="manage",
        read_action="manage",
        parent=_PARENT_MCP_SERVER,
    ),
    _spec(
        "mcp_tool",
        "mcp_tools",
        RT_INTEGRATION_MCP_HUB,
        create_action="manage",
        update_action="manage",
        verbs=("list", "get"),
        read_only=True,
    ),
    # ── Integrations: third-party agent clients ────────────────────────────
    _spec(
        "agent_client",
        "agent_clients",
        RT_AGENT_CLIENTS,
        create_action="manage",
        update_action="manage",
        verbs=("create", "update", "list", "get", _REVOKE_VERB),
    ),
    # REST guards EVERY api-key verb (list/get included) with `manage`.
    _spec(
        "agent_api_key",
        "agent_api_keys",
        RT_API_KEYS,
        create_action="manage",
        update_action="manage",
        verbs=("create", "list", "get", _REVOKE_VERB),
        read_action="manage",
    ),
    # ── System: roles & permission policies ────────────────────────────────
    _spec(
        "user_role",
        "user_roles",
        RT_SYSTEM_PERMISSIONS,
        create_action="manage",
        update_action="manage",
    ),
    _spec(
        "permission_policy",
        "permission_policies",
        RT_SYSTEM_PERMISSIONS,
        create_action="manage",
        update_action="manage",
        parent=_PARENT_USER_ROLE,
    ),
    # ── System: configuration (per-child parity, mirrors REST) ─────────────
    _spec(
        "system_configuration",
        "system_configurations",
        RT_AGENT,
        update_action="update",
        verbs=("list", "get", "update"),
    ),
    # ── System: read-only observation ──────────────────────────────────────
    _spec(
        "dashboard_metrics",
        "dashboard_metrics",
        RT_SYSTEM_OBSERVABILITY,
        create_action="manage",
        update_action="manage",
        verbs=("list", "get"),
        read_only=True,
    ),
    _spec(
        "execution_history",
        "execution_history",
        RT_AGENT_TRAILS,
        create_action="manage",
        update_action="manage",
        verbs=("list", "get"),
        read_only=True,
    ),
    # ── System: decision model providers ───────────────────────────────────
    _spec(
        "decision_model_provider",
        "decision_model_providers",
        RT_SYSTEM_SYSTEM_ONE,
        create_action="manage",
        update_action="manage",
    ),
    _spec(
        "decision_model_availability",
        "decision_model_availabilities",
        RT_SYSTEM_SYSTEM_ONE,
        create_action="manage",
        update_action="manage",
        verbs=("update", "list", "get"),
        parent=_PARENT_DECISION_MODEL_PROVIDER,
    ),
    # ── Tenant admin ───────────────────────────────────────────────────────
    _spec(
        "tenant_setting",
        "tenant_settings",
        RT_TENANT_SETTINGS,
        create_action="manage",
        update_action="manage",
        verbs=("list", "get", "update"),
    ),
    _spec(
        "tenant_member",
        "tenant_members",
        RT_TENANT_MEMBERS,
        create_action="create",
        update_action="manage",
        verbs=("update", "list", "get"),
        parent=_PARENT_TENANT,
    ),
    _spec(
        "tenant_invitation",
        "tenant_invitations",
        RT_TENANT_MEMBERS,
        create_action="create",
        update_action="manage",
        verbs=("create", "list", "get", _REVOKE_VERB),
        parent=_PARENT_TENANT,
    ),
    _spec(
        "tenant_identity_provider",
        "tenant_identity_providers",
        RT_TENANT_IDENTITY_PROVIDERS,
        create_action="manage",
        update_action="manage",
    ),
    # ── Integrations: API integrations (shared tool registry, kind=api) ────
    _spec(
        "api_integration",
        "api_integrations",
        RT_INTEGRATION_API_INTEGRATION,
        create_action="manage",
        update_action="manage",
    ),
    _spec(
        "api_session",
        "api_sessions",
        RT_INTEGRATION_API_INTEGRATION,
        create_action="manage",
        update_action="manage",
        parent=_PARENT_API_INTEGRATION,
    ),
)

#: Families that may register list/get only (no write verb exists for them).
_READ_ONLY_MANAGEMENT_RESOURCES: frozenset[str] = frozenset(
    spec.singular for spec in _MANAGEMENT_RESOURCES if spec.read_only
)

#: Families whose tools are scoped to a parent record.
_PARENT_SCOPED_MANAGEMENT_RESOURCES: frozenset[str] = frozenset(
    spec.singular for spec in _MANAGEMENT_RESOURCES if spec.parent is not None
)

_management_uuid_counter = 19  # continue after get_execution_log (018)

#: Reserved ids owned by the always-loaded meta tools (055..058).  The
#: decision-tool family was added later and must not collide with them.
_RESERVED_META_UUID_INTS: frozenset[int] = frozenset({55, 56, 57, 58})


def _next_management_uuid() -> uuid.UUID:
    global _management_uuid_counter
    while _management_uuid_counter in _RESERVED_META_UUID_INTS:
        _management_uuid_counter += 1
    value = uuid.UUID(f"00000000-0000-0000-0000-{_management_uuid_counter:012d}")
    _management_uuid_counter += 1
    return value


#: Suffix describing a read-only observation family (appended to every one of
#: its tool descriptions so the assistant never looks for a write verb).
_READ_ONLY_FAMILY_NOTE = (
    " This is a read-only observation family — only list and get are "
    "registered; it has no mutating operation."
)


def _management_action(spec: _ManagementFamilySpec, verb: str) -> str:
    """The parity ACTION one verb enforces."""
    if verb in ("list", "get"):
        return spec.read_action
    if verb == "create":
        return spec.create_action
    # update / revoke — a state change carrying the family's write action.
    return spec.update_action


def _management_permission(spec: _ManagementFamilySpec, verb: str) -> str:
    """The ``resource_type:action`` pair one verb requires (for descriptions)."""
    return f"{spec.resource_type}:{_management_action(spec, verb)}"


def _management_parity(
    spec: _ManagementFamilySpec, verb: str
) -> tuple[str, str]:
    """The exact ``(resource_type, action)`` parity pair one verb enforces."""
    return (spec.resource_type, _management_action(spec, verb))


def _build_create_tool(spec: _ManagementFamilySpec) -> SystemTool:
    display = spec.singular.replace("_", " ")
    return SystemTool(
        name=f"create_{spec.singular}",
        description=(
            f"Create a new {display}. Performs the same action as the "
            f"Control Center management UI. Requires "
            f"{_management_permission(spec, 'create')} permission."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": f"Name for the new {display} (must be unique within the workspace)"},
                "data": {"type": "object", "description": f"Field values for the new {display}", "additionalProperties": True},
            },
            "required": ["name"],
        },
        cc_endpoint_path=(
            f"/api/v1/internal/management-tools/create_{spec.singular}"
        ),
        mcp_hub_id=_next_management_uuid(),
        parity=_management_parity(spec, "create"),
        category="management",
    )


def _build_update_tool(spec: _ManagementFamilySpec) -> SystemTool:
    display = spec.singular.replace("_", " ")
    return SystemTool(
        name=f"update_{spec.singular}",
        description=(
            f"Update an existing {display} by id. Performs the same action "
            f"as the Control Center management UI. Requires "
            f"{_management_permission(spec, 'update')} permission."
        ),
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": f"ID of the {display} to update"},
                "name": {"type": "string", "description": f"New name for the {display} (optional)"},
                "data": {"type": "object", "description": "Field values to update", "additionalProperties": True},
            },
            "required": ["id"],
        },
        cc_endpoint_path=(
            f"/api/v1/internal/management-tools/update_{spec.singular}"
        ),
        mcp_hub_id=_next_management_uuid(),
        parity=_management_parity(spec, "update"),
        category="management",
    )


def _build_list_tool(spec: _ManagementFamilySpec) -> SystemTool:
    return SystemTool(
        name=f"list_{spec.plural}",
        description=(
            f"List {spec.plural.replace('_', ' ')} in the current workspace. "
            f"Requires {_management_permission(spec, 'list')} permission."
            f"{_READ_ONLY_FAMILY_NOTE if spec.read_only else ''}"
        ),
        parameters={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Maximum number of records to return (default 50)"},
                "offset": {"type": "integer", "description": "Pagination offset (default 0)"},
            },
            "required": [],
        },
        cc_endpoint_path=f"/api/v1/internal/management-tools/list_{spec.plural}",
        mcp_hub_id=_next_management_uuid(),
        parity=_management_parity(spec, "list"),
        category="management",
    )


def _build_get_tool(spec: _ManagementFamilySpec) -> SystemTool:
    display = spec.singular.replace("_", " ")
    return SystemTool(
        name=f"get_{spec.singular}",
        description=(
            f"Read a single {display} by id. Requires "
            f"{_management_permission(spec, 'get')} permission."
            f"{_READ_ONLY_FAMILY_NOTE if spec.read_only else ''}"
        ),
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": f"ID of the {display} to read"},
                "name": {"type": "string", "description": f"Name of the {display} to read (alternative to id)"},
            },
            "required": [],
        },
        cc_endpoint_path=(
            f"/api/v1/internal/management-tools/get_{spec.singular}"
        ),
        mcp_hub_id=_next_management_uuid(),
        parity=_management_parity(spec, "get"),
        category="management",
    )


def _build_revoke_tool(spec: _ManagementFamilySpec) -> SystemTool:
    display = spec.singular.replace("_", " ")
    return SystemTool(
        name=f"{_REVOKE_VERB}_{spec.singular}",
        description=(
            f"Revoke (or deactivate) a {display} — a NON-DESTRUCTIVE state "
            "change that keeps the record; it never deletes anything and is "
            "idempotent (revoking an already-revoked record succeeds without a "
            f"second change). Requires "
            f"{_management_permission(spec, _REVOKE_VERB)} permission."
            f"{_READ_ONLY_FAMILY_NOTE if spec.read_only else ''}"
        ),
        parameters={
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": f"ID of the {display} to revoke",
                },
                "name": {
                    "type": "string",
                    "description": (
                        f"Name of the {display} to revoke (alternative to id)"
                    ),
                },
                "reason": {
                    "type": "string",
                    "description": (
                        "Optional short reason recorded with the state change"
                    ),
                },
            },
            "required": [],
        },
        cc_endpoint_path=(
            f"/api/v1/internal/management-tools/"
            f"{_REVOKE_VERB}_{spec.singular}"
        ),
        mcp_hub_id=_next_management_uuid(),
        parity=_management_parity(spec, _REVOKE_VERB),
        category="management",
    )


#: verb → tool builder.  Registration raises on a verb that is missing here.
_MANAGEMENT_VERB_BUILDERS: dict[
    str, Callable[[_ManagementFamilySpec], SystemTool]
] = {
    "create": _build_create_tool,
    "update": _build_update_tool,
    "list": _build_list_tool,
    "get": _build_get_tool,
    _REVOKE_VERB: _build_revoke_tool,
}


def _register_management_tools() -> None:
    """Register each family's DECLARED verb subset (never a fixed four).

    Verb order within a family is pinned by ``_VERB_REGISTRATION_ORDER`` so the
    original ten families keep their deployed ``mcp_hub_id`` values.  An
    unknown verb raises — the registry fails closed at import time rather than
    silently dropping a capability.
    """
    for spec in _MANAGEMENT_RESOURCES:
        for verb in _VERB_REGISTRATION_ORDER:
            if verb not in spec.verbs:
                continue
            builder = _MANAGEMENT_VERB_BUILDERS.get(verb)
            if builder is None:
                raise ValueError(
                    f"Unknown management verb {verb!r} declared by family "
                    f"{spec.singular!r}"
                )
            SystemToolRegistry.register(builder(spec))


_register_management_tools()


#: `list_decision_tools` doubles as the authoring catalogue: its result carries
#: the tenant's ENABLED decision models so the assistant can pick a valid
#: `decision_model_availability_id` without a separate family/tool.
_decision_list_tool = SystemToolRegistry.get("list_decision_tools")
if _decision_list_tool is not None:
    _decision_list_tool.description += (
        " The result also contains 'enabled_models' — the tenant's enabled "
        "decision models (availability_id, provider, model_name); use an "
        "availability_id when creating/updating a decision tool. An empty list "
        "means no Decision Model Provider/model is enabled for this tenant."
    )


# ── Typed per-family data schemas (generalized enrichment) ──────────────────
#
# FIX-20261108 (cc-assistant-management-tool-coverage Phase 3): the former
# one-off enrichment functions (_enrich_agent_type_binding_schemas,
# _enrich_agent_role_grant_schemas, _enrich_skill_tool_binding_schemas) are
# subsumed by this single per-family typed schema declaration.  Every
# create_<resource> / update_<resource> tool's ``data`` object gets NAMED,
# TYPED, DESCRIBED properties (replacing the free-form
# ``additionalProperties: true`` pass-through) and the tool description states
# the full field set, required-vs-optional, and additive-merge list semantics.
# The registered tools are MUTATED IN PLACE exactly as the old enrichment did,
# so every ``mcp_hub_id`` and parity pair stays byte-stable.
#
# Field declarations use small schema-builder helpers.  Id-or-name FK fields
# accept a UUID or the entity's exact name (tenant-scoped; unknown → 404).
# Enum fields carry their exact value lists (verified against the SQLAlchemy
# models in app.db.models.agents / scheduling).

_SLUG_PATTERN_HINT = "lowercase letters, digits, hyphens (must match ^[a-z0-9](-?[a-z0-9])*$)"


def _s(desc: str, *, pattern: str | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "string", "description": desc}
    if pattern:
        prop["pattern"] = pattern
    return prop


def _slist(desc: str) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string"},
        "description": desc,
    }


def _objlist(desc: str) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "object", "additionalProperties": True},
        "description": desc,
    }


def _bool_field(desc: str) -> dict[str, Any]:
    return {"type": "boolean", "description": desc}


def _obj_field(desc: str) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": True, "description": desc}


def _enum_field(values: tuple[str, ...], desc: str) -> dict[str, Any]:
    return {
        "type": "string",
        "enum": list(values),
        "description": f"{desc} Allowed values: {', '.join(values)}.",
    }


def _enum_array(values: tuple[str, ...], desc: str) -> dict[str, Any]:
    """An array of strings restricted to *values* (multi-select enum)."""
    return {
        "type": "array",
        "items": {"type": "string", "enum": list(values)},
        "description": f"{desc} Allowed values: {', '.join(values)}.",
    }


def _interval_field(desc: str) -> dict[str, Any]:
    """A whole number of seconds/minutes used by a configuration child."""
    return {"type": "integer", "description": desc}


#: Exact enum value lists (mirrors of the SQLAlchemy models — verified by the
#: registry invariant test against app.db.models).
_INPUT_TYPES: tuple[str, ...] = ("none", "typed", "conversation", "text")  # AgentInputType
_OUTPUT_TYPES: tuple[str, ...] = ("text", "typed")  # AgentOutputType (simplified vocabulary)
_IDENTITY_TYPES: tuple[str, ...] = (
    "realm_user",
    "oauth",
    "service_account",
    "user_delegate",
)  # AgentIdentityType
_IDENTITY_STATUSES: tuple[str, ...] = (
    "active",
    "suspended",
    "deprovisioned",
)  # AgentIdentityStatus
_PROVIDER_TYPES: tuple[str, ...] = (
    "openai",
    "anthropic",
    "litellm_proxy",
    "azure_openai",
    "gemini",
    "mistral",
    "cohere",
    "groq",
    "together",
    "fireworks",
    "perplexity",
    "deepseek",
)  # ModelProvider
_TOKEN_ENFORCEMENT_MODES: tuple[str, ...] = ("observe", "enforce")
_TOKEN_FALLBACK_MODES: tuple[str, ...] = (
    "observe_and_log",
    "stop_on_next_hard_guardrail",
)
_CONVERSATIONAL_VISIBILITY_MODES: tuple[str, ...] = ("enabled", "disabled")
_CONVERSATIONAL_CONTINUATION_POLICIES: tuple[str, ...] = ("allow",)
_TARGET_TYPES: tuple[str, ...] = ("agent",)  # JobTargetType
_DECISION_QUESTION_TYPES: tuple[str, ...] = ("choice", "score", "noul")  # DecisionQuestionType

# ── Enums for the Integrations / System / Tenant Admin families ────────────
# Literal mirrors of the SQLAlchemy enums (the registry must stay importable
# without pulling in the DB layer); the manifest action list is DERIVED so it
# can never drift from the permission manifest.
_CHANNEL_TYPES: tuple[str, ...] = (
    "SMTP",
    "SENDGRID",
    "RESEND",
    "TEAMS_WEBHOOK",
    "SLACK_WEBHOOK",
)  # ChannelType
_DELIVERY_STATUSES: tuple[str, ...] = ("pending", "delivered", "failed")  # DeliveryStatus
_MCP_SESSION_AUTH_TYPES: tuple[str, ...] = (
    "api_key",
    "bearer_token",
    "basic_auth",
    "oauth2",
    "none",
    "passthrough",
)  # McpSessionAuthType
#: API-session auth subset (oauth2 and passthrough remain MCP-only).
_API_SESSION_AUTH_TYPES: tuple[str, ...] = (
    "api_key",
    "bearer_token",
    "basic_auth",
    "none",
)
_CREDENTIAL_REQUIREMENTS: tuple[str, ...] = (
    "platform_held",
    "per_identity",
    "none",
)  # CredentialRequirement
_AGENT_CLIENT_KEY_TYPES: tuple[str, ...] = ("secret", "publishable")  # AgentClientKeyType
_AGENT_CLIENT_STATUSES: tuple[str, ...] = ("active", "inactive")  # AgentClientStatus
_AGENT_CLIENT_RATE_LIMIT_WINDOWS: tuple[str, ...] = (
    "per_minute",
    "per_hour",
    "per_day",
)  # AgentClientRateLimitWindow
_POLICY_EFFECTS: tuple[str, ...] = ("allow", "deny")  # PolicyEffect
_IDP_PROVIDER_SCOPES: tuple[str, ...] = ("user", "agent")
_IDP_PROVIDER_TYPES: tuple[str, ...] = (
    "oidc_generic",
    "keycloak",
    "azure_entraid",
)
_DECISION_PROVIDER_TYPES: tuple[str, ...] = ("typesafe",)  # SystemOneProviderType
_DECISION_DISABLED_REASONS: tuple[str, ...] = (
    "manual",
    "vendor_cascaded",
)  # DecisionModelAvailabilityDisabledReason
_TENANT_ROLES: tuple[str, ...] = (
    "platform_admin",
    "tenant_admin",
    "member",
)  # TenantRole
_TENANT_MEMBERSHIP_STATUSES: tuple[str, ...] = ("active", "suspended")
_DEFAULT_TENANT_ROLES: tuple[str, ...] = (
    "tenant_system_admin",
    "agent_manager",
    "agent_executor",
    "agent_viewer",
)  # DefaultTenantRole preset keys

#: Every action declared anywhere in the permission manifest — policy
#: statements may only name these.
_MANIFEST_ACTIONS: tuple[str, ...] = tuple(
    sorted({action for entry in ResourceTypeManifest.values() for action in entry["actions"]})
)


_ID_OR_NAME = "(accepts a UUID or the entity's exact name, tenant-scoped; unknown value fails with 404 and no partial write)"

_GUARDRAIL_FIELDS: dict[str, Any] = {
    "guardrail_max_iterations": {
        "type": "integer",
        "description": "Guardrail: max LLM iterations per execution (1–1000; default 10).",
    },
    "guardrail_max_delegation_depth": {
        "type": "integer",
        "description": (
            "Guardrail: max agent-to-agent delegation depth (non-negative "
            "integer; default 3). This configured value is the sole depth limit "
            "— no platform upper bound applies."
        ),
    },
    "guardrail_max_delegated_steps": {
        "type": "integer",
        "description": "Guardrail: max delegated steps across the delegation tree (0–5000; default 20).",
    },
    "guardrail_execution_timeout_seconds": {
        "type": "integer",
        "description": "Guardrail: whole-execution timeout in seconds (1–86400; default 300).",
    },
    "guardrail_token_budget": {
        "type": "integer",
        "description": "Guardrail: optional token budget per execution (1–10000000; omit for none).",
    },
    "guardrail_token_enforcement_mode": _enum_field(
        _TOKEN_ENFORCEMENT_MODES,
        "Guardrail token enforcement mode (default observe; conversational agent types cannot use enforce).",
    ),
    "guardrail_token_fallback_mode": _enum_field(
        _TOKEN_FALLBACK_MODES,
        "Guardrail fallback when the provider cannot hard-enforce tokens (default observe_and_log).",
    ),
    "guardrail_conversational_token_visibility_mode": _enum_field(
        _CONVERSATIONAL_VISIBILITY_MODES,
        "Whether conversational token-usage snapshots are emitted (default enabled).",
    ),
    "guardrail_conversational_continuation_policy": _enum_field(
        _CONVERSATIONAL_CONTINUATION_POLICIES,
        "Conversational continuation behavior after the token threshold is reached (default allow).",
    ),
}

_SOP_STEP_TYPES: tuple[str, ...] = ("skill_invocation", "agent_delegation")  # SopStepType

_SOP_STEP_ITEMS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "order": {
            "type": "integer",
            "description": "REQUIRED integer position of the step in the ordered list.",
        },
        "step_type": _enum_field(
            _SOP_STEP_TYPES,
            "Kind of step (default skill_invocation).",
        ),
        "skill_id": _s(
            f"Skill {_ID_OR_NAME} — REQUIRED for skill_invocation steps; not allowed on agent_delegation steps."
        ),
        "target_agent_type_id": _s(
            f"Target agent type {_ID_OR_NAME} — REQUIRED for agent_delegation steps; "
            "not allowed on skill_invocation steps. Delegation steps gate the permissions "
            "of every role bound to this SOP."
        ),
        "name": _s("Optional short step name."),
        "description": _s("Optional step description."),
        "step_config": _obj_field("Optional JSON configuration for the step."),
    },
    "required": ["order"],
    "additionalProperties": False,
}

#: One permission statement (role polices) — shared by ``user_role`` (nested
#: convenience list) and ``permission_policy`` (the standalone child family).
_POLICY_STATEMENT_ITEMS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "module": _s(
            "Resource type the statement applies to — a manifest type such as "
            "agent::skills, or a wildcard (agent::*, *::*)."
        ),
        "effect": _enum_field(_POLICY_EFFECTS, "allow or deny (default allow)."),
        "actions": _enum_array(
            _MANIFEST_ACTIONS, "Manifest actions granted/denied by the statement."
        ),
        "resources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "resource_type": _s(
                        "Resource type — a manifest type (e.g. agent::skills) or a "
                        "namespace wildcard (agent::*, *::*)."
                    ),
                    "resource_id": _s(
                        "Optional single resource id (omit for every resource of that "
                        "type)."
                    ),
                },
                "required": ["resource_type"],
                "additionalProperties": False,
            },
            "description": "Resources the statement covers.",
        },
    },
    "required": ["module", "actions", "resources"],
    "additionalProperties": False,
}

#: Per-family ``data`` field declarations.  ``create`` / ``update`` select
#: which optional extras apply; ``required_create`` lists fields the handler
#: rejects a create without; ``required_update`` overrides the update tool's
#: required arguments (default ``id``); ``merge`` lists additive-merge list
#: fields; ``filters`` / ``read_only_fields`` are added to the family's
#: ``list``/``get`` tools; ``note`` is appended to every tool description.
_MANAGEMENT_DATA_FIELDS: dict[str, dict[str, Any]] = {
    "skill": {
        "fields": {
            "description": _s("Short description of what the skill does."),
            "instructions": _s("Skill instructions shown to agents that invoke it."),
            "is_active": _bool_field("Whether the skill is active (default true)."),
            "tool_ids": _slist(
                f"MCP tool UUIDs to BIND to the skill {_ID_OR_NAME}. Bindings are "
                "additive and idempotent. Discover tools with get_mcp_server first."
            ),
            "tool_names": _slist(
                "Canonical server____tool names to BIND to the skill "
                "(e.g. 'supabase____run_sql', 'cc____create_skill'); bindings are "
                "additive and idempotent; tenant-scoped; unknown name → 404. "
                "cc____ tools are Control Center management capabilities."
            ),
        },
        "required_create": (),
        "merge": ("tool_ids", "tool_names"),
        "merge_note": (
            "TOOL BINDINGS are ADDITIVE: provided tools are added to the existing set, "
            "existing bindings are never removed, re-binding is an idempotent no-op, and "
            "an unknown tool fails the whole call with 404 (no partial write). A skill "
            "without at least one bound tool cannot do anything."
        ),
    },
    "sop": {
        "fields": {
            "description": _s("Short description of the SOP."),
            "instructions": _s("SOP instructions / procedure body."),
            "is_active": _bool_field("Whether the SOP is active (default true)."),
            "steps": {
                "type": "array",
                "items": _SOP_STEP_ITEMS,
                "description": (
                    "Ordered SOP steps. REPLACE semantics: on update_sop the provided list "
                    "REPLACES the entire existing step list — omitted steps are DELETED — so "
                    "ALWAYS send the complete desired list (omitting 'steps' leaves them "
                    "untouched). Each skill_invocation step REQUIRES skill_id (skill id or "
                    "exact name); each agent_delegation step REQUIRES target_agent_type_id "
                    "(agent type id or exact name) — delegation steps gate the role "
                    "permissions of every role bound to the SOP."
                ),
            },
        },
        "required_create": (),
        "merge": (),
        "update_note": (
            "STEP LIST is a FULL REPLACEMENT, not additive: when 'steps' is present in an "
            "update it replaces the whole ordered list and omitted steps are deleted; when "
            "'steps' is absent the existing steps are untouched. Replacing steps invalidates "
            "the permission cache of every role bound to the SOP (agent_delegation steps "
            "affect allowed agent types)."
        ),
    },
    "agent_type": {
        "fields": {
            "description": _s("Short description of the agent type."),
            "identity_id": _s(f"Agent identity to attach to the type {_ID_OR_NAME}."),
            "role_id": _s(f"Agent role to attach to the type {_ID_OR_NAME}."),
            "model_id": _s(
                "Provider-scoped model identifier (e.g. 'gpt-4o') — must exist in an "
                "ENABLED model of a tenant Model Configuration (see list_model_configs)."
            ),
            "is_active": _bool_field("Whether the agent type is active (default true)."),
            "system_instruction": _s("System instruction for the agent."),
            "input_type": _enum_field(
                _INPUT_TYPES,
                "How the agent accepts input (default none). 'text' requires an "
                "input_description. 'conversation' is the only input type for a "
                "conversational agent (it then has NO result-type setting and NO "
                "data-type contract). 'typed' requires an input contract "
                "(input_data_type_id).",
            ),
            "input_schema": _obj_field(
                "Legacy free-text JSON schema for typed input (input_type=typed). Readable "
                "and accepted for compatibility; prefer input_data_type_id."
            ),
            "input_data_type_id": _s(
                f"Agent Data Type for the input contract {_ID_OR_NAME}. Only valid when "
                "input_type=typed; REJECTED for conversational agent types — structured 400."
            ),
            "output_type": _enum_field(
                _OUTPUT_TYPES,
                "Declared result type (default text; conversational agents are always "
                "text — no selector). Legacy values auto/markdown/json are RETIRED — "
                "never send them for a create/update.",
            ),
            "output_schema": _obj_field(
                "Legacy free-text JSON schema for output (read-only guidance; never enforced)."
            ),
            "output_data_type_id": _s(
                f"Agent Data Type for typed results {_ID_OR_NAME} — REQUIRED when "
                "output_type=typed and forbidden otherwise. REJECTED for conversational "
                "(input_type=conversation) agent types — structured 400."
            ),
            "skill_ids": _slist(f"Skill ids or names to ASSOCIATE with the agent type {_ID_OR_NAME}; bindings are additive and idempotent."),
            "sop_ids": _slist(f"SOP ids or names to ASSOCIATE with the agent type {_ID_OR_NAME}; bindings are additive and idempotent."),
            **_GUARDRAIL_FIELDS,
        },
        "required_create": (),
        "merge": ("skill_ids", "sop_ids"),
        "merge_note": (
            "SKILL/SOP BINDINGS are ADDITIVE: provided entries are added, existing bindings "
            "are never removed, re-binding is an idempotent no-op. An agent type should always "
            "have at least one skill/SOP associated (or an assigned role) by the time it is "
            "written, otherwise it cannot act."
        ),
    },
    "agent_role": {
        "fields": {
            "description": _s("Short description of the role."),
            "skill_ids": _slist(f"Skill ids or names to GRANT to the role {_ID_OR_NAME}; grants are additive and idempotent."),
            "sop_ids": _slist(f"SOP ids or names to GRANT to the role {_ID_OR_NAME}; grants are additive and idempotent."),
            "mcp_session_mappings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "server": _s(f"MCP server {_ID_OR_NAME} — REQUIRED."),
                        "session": _s(
                            "MCP session id, or the session NAME scoped to that server "
                            "(session names are unique per server) — REQUIRED; must belong "
                            "to that server."
                        ),
                    },
                    "required": ["server", "session"],
                    "additionalProperties": False,
                },
                "description": (
                    "Explicit MCP session mappings for the role (each {server, session}, "
                    "both id-or-name) — one session per MCP "
                    "server (agent MCP tools only work when the role maps a session for "
                    "every server its skills touch). Additive: mappings are added, never "
                    "removed or re-pointed. After explicit mappings, defaults apply "
                    "automatically so EVERY server ends up mapped: a server with a "
                    "passthrough session defaults to it; a server with exactly one "
                    "session defaults to that; a server with MULTIPLE sessions defaults "
                    "to the FIRST one (is_default first, then oldest) and the tool "
                    "response carries a warning — CONFIRM the defaulted session with the "
                    "user (alternatives are listed in the warning) and re-map if needed."
                ),
            },
        },
        "required_create": (),
        "merge": ("skill_ids", "sop_ids", "mcp_session_mappings"),
        "merge_note": (
            "GRANTS are ADDITIVE: provided entries are added, existing grants are never "
            "removed, re-granting is an idempotent no-op. Role-based agents get their runtime "
            "tool access from the role's grants, so every skill/SOP the agent needs MUST be "
            "granted to its role. MCP SESSION MAPPINGS: one session per server per role; "
            "mappings are added, never removed or re-pointed (re-mapping a server to a "
            "different session is a 409 conflict). Every MCP server the role's skills touch "
            "needs a mapped session or the MCP tools will not work for agents using the "
            "role — check the response 'warnings' for multi-session servers that were "
            "defaulted to the first session and confirm the choice with the user "
            "(alternatives are listed in the warning)."
        ),
    },
    "agent_identity": {
        "fields": {
            "description": _s("Short description of the identity (not a write field on create)."),
            "realm_name": _s("Agent-realm name the identity lives in."),
            "realm_username": _s("Username within the agent realm."),
            "status": _enum_field(_IDENTITY_STATUSES, "Lifecycle status (default active)."),
            "identity_type": _enum_field(
                _IDENTITY_TYPES,
                "Type of OIDC principal (create only, default realm_user; not updatable).",
            ),
            "role_ids": _slist(
                f"Role ids or names to ASSIGN to the identity {_ID_OR_NAME} (update only; "
                "assignments are additive and idempotent)."
            ),
        },
        "required_create": (),
        "create_only": ("identity_type",),
        "update_only": ("role_ids",),
        "merge": ("role_ids",),
        "merge_note": (
            "ROLE ASSIGNMENTS are ADDITIVE: provided roles are added, existing assignments "
            "are never removed, re-assigning is an idempotent no-op. Tokens and credentials "
            "are never accepted or returned."
        ),
    },
    "model_config": {
        "fields": {
            "display_name": _s("Display name (alternative key to the top-level name argument)."),
            "provider_type": _enum_field(_PROVIDER_TYPES, "LLM provider (REQUIRED at create)."),
            "api_base_url": _s("Optional API base URL override."),
            "api_key": _s(
                "WRITE-ONLY API key — accepted and encrypted at storage, NEVER echoed in any result."
            ),
            "enabled_models": _slist("Model identifiers enabled for this config."),
            "is_disabled": _bool_field("Vendor-level disable toggle (default false)."),
        },
        "required_create": ("provider_type",),
        "merge": (),
    },
    "schedule": {
        "fields": {
            "description": _s("Short description of the schedule."),
            "cron_expression": _s(
                "Cron expression (e.g. '0 9 * * *'); alias 'cron' accepted. REQUIRED at create."
            ),
            "cron": _s("Alias for cron_expression."),
            "payload": _obj_field("JSON object payload passed to the target on each trigger."),
            "target_type": _enum_field(
                _TARGET_TYPES, "Schedule target type (create only, default agent; immutable after create)."
            ),
            "target_id": _s(
                f"Target entity (agent type) {_ID_OR_NAME}. REQUIRED at create; immutable after create."
            ),
            "agent_type_id": _s("Alias for target_id for agent schedules."),
        },
        "required_create": ("cron_expression", "target_id"),
        "create_only": ("target_type", "target_id", "agent_type_id", "cron"),
        "update_only": (),
        "merge": (),
        "update_note": (
            "Updates accept name, description, cron_expression and payload only — "
            "target_type/target_id are immutable after create; changing the cron expression "
            "re-registers the schedule with the scheduler."
        ),
    },
    "data_type": {
        "fields": {
            "description": _s("Short description of the data type."),
            "slug": _s(
                f"URL-safe slug, unique per tenant (create only; REQUIRED at create; immutable after create). Pattern: {_SLUG_PATTERN_HINT}."
            ),
            "fields": _objlist(
                "Typed field definitions (each: name, type one of string/number/boolean/date/datetime/enum, "
                "required, enum values when type=enum). At least one field; duplicate field names rejected. REQUIRED at create. "
                "Date/time CONTRACT: date fields are stored AND displayed by the UI in the FIXED format "
                "YYYY-MM-DD (date picker); datetime fields are stored as YYYY-MM-DDTHH:MM and displayed "
                "YYYY-MM-DD HH:mm (date+time picker). The UI, database and agents all use these exact "
                "formats — when writing field descriptions, examples or instructions, always state dates "
                "in YYYY-MM-DD and date-times in YYYY-MM-DD HH:mm; NEVER use locale formats like DD/MM/YYYY."
            ),
        },
        "required_create": ("slug", "fields"),
        "create_only": ("slug",),
        "merge": (),
    },
    "mcp_server": {
        "fields": {
            "description": _s("Short description of the server connection."),
            "slug": _s(
                f"URL-safe slug, unique per tenant (create only; REQUIRED at create; immutable after create). Pattern: {_SLUG_PATTERN_HINT}."
            ),
            "base_url": _s("Base URL of the MCP server (REQUIRED at create)."),
        },
        "required_create": ("slug", "base_url"),
        "create_only": ("slug",),
        "merge": (),
    },
    "decision_tool": {
        "fields": {
            "purpose": _s(
                "What this decision tool judges, in plain language. Drives the "
                "auto-generated tool description that skills/agents/MCP clients see."
            ),
            "input_data_type_id": _s(
                f"Agent Data Type for the input state {_ID_OR_NAME}. REQUIRED "
                "for an enabled tool."
            ),
            "output_data_type_id": _s(
                "LEGACY / deprecated. Do NOT send it for new tools. When no "
                "'questions' are supplied it still SEEDS the answer contract "
                "from that data type's fields (compatibility only); the "
                "reference itself is retired and changes nothing else."
            ),
            "state_preset": _obj_field(
                "Optional mapping of state keys to input properties: "
                "{state_key: {source: 'input', key: '<input data type field>'}}. "
                "With no mapping a key resolves 1:1 to the same-named input field."
            ),
            "act_threshold": {
                "type": "number",
                "description": "Confidence at or above which the caller may act automatically (0–1; default 0.6; must be ≥ confirm_threshold).",
            },
            "confirm_threshold": {
                "type": "number",
                "description": "Confidence at or above which the caller should confirm before acting (0–1; default 0.2).",
            },
            "decision_model_availability_id": _s(
                "Enabled decision model availability id — REQUIRED in practice. "
                "Get it from list_decision_tools' 'enabled_models' list "
                "(provider enabled AND model enabled); a model name is also "
                "accepted when it uniquely matches an enabled model."
            ),
            "enabled": _bool_field(
                "Whether the tool is enabled for use (default true). Enabling requires an input data type and at least one question (the answer contract)."
            ),
            "questions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "question_key": _s("REQUIRED unique key for this answer — it becomes the returned field key."),
                        "question_type": _enum_field(
                            _DECISION_QUESTION_TYPES,
                            "choice = pick an option; score = ordered rubric score; noul = binary numeric judgment.",
                        ),
                        "instructions": _s("Question text / instructions the model evaluates (multi-line allowed)."),
                        "criteria_options": {
                            "type": ["object", "array", "null"],
                            "description": (
                                "choice → object mapping option key → description; score → ordered "
                                "rubric list; noul → omit/null. These ARE the returned shape: the tool "
                                "persists a contract derived 1:1 from them."
                            ),
                        },
                        "is_required": _bool_field("Whether an answer is required (default true)."),
                        "ordering": {"type": "integer", "description": "Position in the ordered question list (default follows array order)."},
                    },
                    "required": ["question_key"],
                    "additionalProperties": False,
                },
                "description": (
                    "The questions define what the tool returns. On update the provided "
                    "list REPLACES the question set (and therefore the saved contract)."
                ),
            },
        },
        "required_create": (),
        "merge": (),
        "update_note": (
            "Decision-tool NAME is immutable after create. A decision tool is only "
            "useful when enabled AND it has an input data type and at least one "
            "question (its answer contract); bind it to a SKILL (by "
            "'decision____<name>' or its virtual tool id) so roles/agents can reach "
            "it. Editing the tool expires the plans of the agents that use it."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # Integrations — notifications
    # ══════════════════════════════════════════════════════════════════════
    "notification_channel": {
        "fields": {
            "description": _s("Short description of the channel."),
            "channel_type": _enum_field(
                _CHANNEL_TYPES,
                "Delivery channel type (REQUIRED at create; immutable after create).",
            ),
            "is_active": _bool_field("Whether the channel is active (default true)."),
            "properties": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": _s("Property key (e.g. 'host', 'port', 'from_address')."),
                        "value": _s("Non-secret property value."),
                    },
                    "required": ["key"],
                    "additionalProperties": False,
                },
                "description": (
                    "NON-SECRET channel properties only ({key, value}); a provided key "
                    "is added or replaced and omitted keys are left unchanged. SECRET "
                    "properties (mail password, API token, webhook secret) are NOT "
                    "accepted here — they are configured/rotated in the Integrations "
                    "UI and the result reports them as configured indicators."
                ),
            },
        },
        "required_create": ("channel_type",),
        "create_only": ("channel_type",),
        "merge": (),
        "note": (
            "Secret channel credentials are never accepted or echoed by this toolset; "
            "the result reports configured indicators only."
        ),
    },
    "notification_recipient_group": {
        "fields": {
            "description": _s("Short description of the recipient group."),
            "slug": _s(
                "URL-safe slug, unique per tenant (create only; derived from the name "
                f"when omitted). Pattern: {_SLUG_PATTERN_HINT}."
            ),
            "is_active": _bool_field("Whether the group is active (default true)."),
            "channel_additions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "channel": _s(
                            f"Notification channel {_ID_OR_NAME} — REQUIRED."
                        ),
                        "recipient_properties": _obj_field(
                            "Channel-specific recipient data "
                            "(e.g. {'recipients': ['ops@example.com']})."
                        ),
                    },
                    "required": ["channel"],
                    "additionalProperties": False,
                },
                "description": (
                    "Channels to ADD to this group together with their recipient "
                    "properties. ADDITIVE and idempotent — a mapping is never removed "
                    "(removal is delete-shaped and not exposed)."
                ),
            },
        },
        "required_create": (),
        "create_only": ("slug",),
        "merge": ("channel_additions",),
        "merge_note": (
            "CHANNEL MAPPINGS are ADDITIVE: provided channels are added (recipient "
            "properties are replaced for an already-mapped channel), existing "
            "mappings are never removed, and re-adding is an idempotent no-op."
        ),
    },
    "notification_log": {
        "filters": {
            "status": _enum_field(_DELIVERY_STATUSES, "Filter by delivery status."),
            "channel_id": _s("Filter by notification channel id or exact name."),
            "group_id": _s("Filter by recipient group id or exact name."),
            "date_from": _s("ISO-8601 lower bound on the delivery timestamp."),
            "date_to": _s("ISO-8601 upper bound on the delivery timestamp."),
        },
        "read_note": (
            "Immutable delivery records: read-only (only list and get are "
            "registered), and failed deliveries are answered with their "
            "recorded error."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # Integrations — MCP hub
    # ══════════════════════════════════════════════════════════════════════
    "mcp_session": {
        "fields": {
            "description": _s("Short description of what this session is for."),
            "auth_type": _enum_field(
                _MCP_SESSION_AUTH_TYPES,
                "How this session authenticates (default api_key). 'passthrough' "
                "forwards the executing identity's own token.",
            ),
            "credential_requirement": _enum_field(
                _CREDENTIAL_REQUIREMENTS,
                "Configuration-time credential declaration (default platform_held). "
                "passthrough sessions MUST declare per_identity; sessions with stored "
                "credentials are platform_held.",
            ),
            "identity_subject": _s(
                "Agent identity or role this session is bound to (binding label)."
            ),
            "identity_binding": _obj_field(
                "Structured identity/role binding, e.g. {kind: 'identity'|'role', "
                "id: '<id-or-name>'}. A session maps to ONE agent identity or role."
            ),
            "is_default": _bool_field(
                "Designate this as the server's default session (at most one per server)."
            ),
            "is_active": _bool_field("Whether the session is active (default true)."),
        },
        "required_create": (),
        "create_only": (),
        "update_only": ("is_active",),
        "merge": (),
        "note": (
            "CREDENTIAL MATERIAL is absent from this schema and never echoed: stored "
            "credentials (api_key/bearer_token/basic_auth/oauth2) are entered and "
            "rotated in the MCP Hub UI, and omitting them on update preserves the "
            "stored value. A passthrough session declares per-identity credentials and "
            "cannot carry stored credentials; a stored-credential session cannot "
            "declare per_identity. Reads require integration::mcp_hub:manage, "
            "mirroring REST."
        ),
    },
    "mcp_tool": {
        "filters": {
            "server_id": _s(
                f"MCP server {_ID_OR_NAME} — scope the discovered tools to one server."
            ),
        },
        "read_note": (
            "Synced tool-discovery rows: read-only discovery (name, original name, "
            "description, active state), scoped by the server reference. No credential "
            "field exists and nothing here mutates a record."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # Integrations — third-party agent clients
    # ══════════════════════════════════════════════════════════════════════
    "agent_client": {
        "fields": {
            "slug": _s(
                "URL-safe slug, unique per tenant (create only; derived from the name "
                f"when omitted). Pattern: {_SLUG_PATTERN_HINT}."
            ),
            "agent_type_id": _s(
                f"The ONE agent type this client may invoke {_ID_OR_NAME} — REQUIRED "
                "at create; immutable after create."
            ),
            "key_type": _enum_field(
                _AGENT_CLIENT_KEY_TYPES,
                "Credential class (REQUIRED at create; immutable): 'secret' is "
                "server-side, 'publishable' is browser-safe and requires at least one "
                "allowed origin.",
            ),
            "allowed_origins": _slist(
                "Serving origins allowed to use a publishable client (wildcards "
                "supported, e.g. https://*.acme.com). Requests from a non-allowlisted "
                "origin, or with no Origin header, are rejected at the gateway."
            ),
            "rate_limit": _interval_field(
                "Maximum requests per rate_limit_window (omit for no per-client limit)."
            ),
            "rate_limit_window": _enum_field(
                _AGENT_CLIENT_RATE_LIMIT_WINDOWS,
                "Window the per-client rate limit is measured over.",
            ),
            "expires_at": _s(
                "Optional expiry (ISO-8601 datetime); omit for a credential that never "
                "expires."
            ),
            "status": _enum_field(
                _AGENT_CLIENT_STATUSES,
                "active or inactive (deactivation/re-activation). Permanent "
                "invalidation is the separate revoke tool.",
            ),
        },
        "required_create": ("agent_type_id", "key_type"),
        "create_only": ("slug", "agent_type_id", "key_type", "expires_at"),
        "update_only": ("status",),
        "merge": (),
        "note": (
            "The minted client credential is delivered ONCE by the existing "
            "Integrations UI credential response and is NEVER returned here; the "
            "assistant must state that delivery path before the write. Credential "
            "rotation is not a registered operation (UI only). A client is an "
            "input-interface grant, not an identity: it cannot list or call tools."
        ),
    },
    "agent_api_key": {
        "fields": {
            "agent_identity_id": _s(
                f"Agent identity the key authenticates as {_ID_OR_NAME} — REQUIRED at "
                "create; immutable."
            ),
            "agent_role_id": _s(
                f"Agent role whose permission set the key inherits {_ID_OR_NAME} — "
                "REQUIRED at create; immutable."
            ),
            "expires_at": _s(
                "Optional expiry (ISO-8601 datetime); omit for a key that never expires."
            ),
        },
        "required_create": ("agent_identity_id", "agent_role_id"),
        "create_only": ("agent_identity_id", "agent_role_id", "expires_at"),
        "merge": (),
        "note": (
            "The key VALUE is never a field and is never returned: the clear-text key "
            "is revealed ONCE by the API-Key UI at creation, and the assistant must "
            "state that delivery path before the write. No update and no rotate: the "
            "only state change is the idempotent revoke. Reads require "
            "agent::api_keys:manage, mirroring REST."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # System — roles and permission policies
    # ══════════════════════════════════════════════════════════════════════
    "user_role": {
        "fields": {
            "description": _s("Short description of what this role is for."),
            "policy_statements": {
                "type": "array",
                "items": _POLICY_STATEMENT_ITEMS,
                "description": (
                    "Permission statements to ADD to this role. Each statement is "
                    "{module, effect, actions, resources}; statements are additive "
                    "(removal is delete-shaped and not exposed). Use "
                    "create_permission_policy to author one statement at a time."
                ),
            },
        },
        "required_create": (),
        "merge": (),
        "note": (
            "ROLE NAME is unique per tenant and immutable after create. Only roles of "
            "this tenant are addressable; platform/system roles are refused."
        ),
    },
    "permission_policy": {
        "fields": {
            "module": _s(
                "Manifest module the statement applies to (agent, integration, system, "
                "tenant). REQUIRED at create."
            ),
            "effect": _enum_field(
                _POLICY_EFFECTS, "allow or deny (default allow)."
            ),
            "actions": _enum_array(
                _MANIFEST_ACTIONS,
                "Manifest actions granted/denied by the statement. REQUIRED at create.",
            ),
            "resources": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "resource_type": _s(
                            "Resource type — a manifest type (e.g. agent::skills) or a "
                            "namespace wildcard (agent::*, *::*)."
                        ),
                        "resource_id": _s(
                            "Optional single resource id (omit for every resource of "
                            "that type)."
                        ),
                    },
                    "required": ["resource_type"],
                    "additionalProperties": False,
                },
                "description": (
                    "Resources the statement covers. REQUIRED at create; only types "
                    "declared in the permission manifest are accepted."
                ),
            },
        },
        "required_create": ("module", "actions", "resources"),
        "merge": (),
        "note": (
            "A policy statement is a CHILD of a role: identify the parent role with "
            "role_id or the role's exact name. Actions are limited to the actions the "
            "permission manifest declares."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # System — configuration and read-only observation
    # ══════════════════════════════════════════════════════════════════════
    "system_configuration": {
        "fields": {
            "assistant_model_id": _s(
                "Control Center Assistant model id — must be an ENABLED model of one of "
                "this tenant's Model Configurations (null clears the binding)."
            ),
            "workflow_generation_model_id": _s(
                "Workspace authoring model id (Skill/SOP generation, implementation and "
                "optimization plans); null clears back to the fallback."
            ),
            "optimizer_model_id": _s(
                "Optional optimizer model id; null clears it so optimization inherits "
                "the workspace authoring model."
            ),
        },
        "required_create": (),
        "create_only": (),
        "merge": (),
        "read_only_fields": {
            "conversation_turn_resume_ttl_seconds": _interval_field(
                "READ-ONLY here: the answerable window in seconds for a paused "
                "conversational turn. Update it with update_tenant_setting "
                "(key conversation_turn_resume_ttl_seconds)."
            ),
        },
        "note": (
            "Per-tenant AGGREGATE READ plus per-child UPDATE — there is NO create. Only "
            "the three model children are writable here; the conversation-turn TTL "
            "child is read-only in this family and is written through the "
            "tenant_setting family."
        ),
    },
    "dashboard_metrics": {
        "filters": {
            "date_from": _s(
                "ISO-8601 lower bound for the time-sensitive metrics (default: start of "
                "today)."
            ),
            "date_to": _s("ISO-8601 upper bound for the time-sensitive metrics."),
        },
        "read_note": (
            "Read-only operational indicators (snapshot counts plus time-sensitive "
            "metrics). A card the caller may not read is reported as 'permission "
            "denied' instead of failing the call. Nothing is written."
        ),
    },
    "execution_history": {
        "filters": {
            "status": _s(
                "Filter by execution status (e.g. completed, failed, running)."
            ),
            "agent_type_id": _s(f"Filter by agent type {_ID_OR_NAME}."),
            "session_id": _s("Filter by execution session id."),
            "date_from": _s("ISO-8601 lower bound on the execution start."),
            "date_to": _s("ISO-8601 upper bound on the execution start."),
        },
        "read_note": (
            "Read-only execution and session history (status, timing, agent, failure "
            "reason). No write, retry or delete path exists."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # System — decision model providers
    # ══════════════════════════════════════════════════════════════════════
    "decision_model_provider": {
        "fields": {
            "display_name": _s(
                "Display name (alternative key to the top-level name argument)."
            ),
            "provider_type": _enum_field(
                _DECISION_PROVIDER_TYPES, "Vendor/provider type (REQUIRED at create)."
            ),
            "base_url": _s("Vendor base URL (REQUIRED at create)."),
            "api_key": _s(
                "WRITE-ONLY vendor credential — encrypted at storage and NEVER echoed in "
                "any result. Omit on update to PRESERVE the stored credential."
            ),
            "enabled": _bool_field(
                "Per-vendor enabled flag (default true); disabling cascades to the "
                "vendor's model availability rows."
            ),
            "enabled_models": _slist(
                "Model identifiers enabled for this provider (the model list)."
            ),
        },
        "required_create": ("provider_type", "base_url"),
        "merge": (),
        "note": (
            "Credentials are never returned — a configured indicator is reported "
            "instead, and replacing the credential is done by supplying api_key again "
            "in the UI. Per-model enablement is managed as the parent-scoped "
            "decision_model_availability family. Reads require "
            "system::system_one:read; writes require manage."
        ),
    },
    "decision_model_availability": {
        "fields": {
            "is_disabled": _bool_field(
                "Disabled state of this model (default false = enabled)."
            ),
            "disabled_reason": _enum_field(
                _DECISION_DISABLED_REASONS,
                "Why the model is disabled: 'manual' (operator toggle) or "
                "'vendor_cascaded' (mirrors the parent provider's disabled state).",
            ),
        },
        "required_create": (),
        "merge": (),
        "filters": {
            "model_name": _s(
                "Filter by model name — availability is keyed by the parent provider "
                "plus the model name."
            ),
            "is_disabled": _bool_field("Filter to enabled or disabled models."),
        },
        "note": (
            "No create: one availability row exists per (provider, model). Address the "
            "parent provider with provider_id or its exact name and the row by id or "
            "model_name; enabling/disabling uses the vendor catalogue so the "
            "manual/vendor-cascaded reason stays accurate."
        ),
    },
    # ══════════════════════════════════════════════════════════════════════
    # Tenant admin
    # ══════════════════════════════════════════════════════════════════════
    "tenant_setting": {
        "fields": {
            "key": _s(
                "Setting key, unique per tenant (REQUIRED), e.g. "
                "'conversation_turn_resume_ttl_seconds'."
            ),
            "value": _obj_field("JSON value stored for the key."),
            "conversation_turn_resume_ttl_seconds": _interval_field(
                "Convenience for the conversation-turn answerable window in seconds "
                "(default 86400 = 24h; expiry is not the same as the 240s approval "
                "timeout)."
            ),
        },
        "required_create": (),
        "required_update": ("key",),
        "merge": (),
        "note": (
            "Per-tenant key/value store: SINGLE-ROW per (tenant, key), so there is no "
            "create — update upserts by key. The tenant always comes from the session "
            "context and is never an argument."
        ),
    },
    "tenant_member": {
        "fields": {
            "tenant_role": _enum_field(
                _TENANT_ROLES, "Tenant role granted to the member."
            ),
            "status": _enum_field(
                _TENANT_MEMBERSHIP_STATUSES,
                "Membership status: active or suspended.",
            ),
        },
        "required_create": (),
        "merge": (),
        "filters": {
            "tenant_role": _enum_field(
                _TENANT_ROLES, "Filter members by tenant role."
            ),
            "status": _enum_field(
                _TENANT_MEMBERSHIP_STATUSES, "Filter members by status."
            ),
        },
        "note": (
            "No create: membership is created by an INVITATION, never by the "
            "assistant; only role and status change here. Membership removal/deletion "
            "is not exposed, and the root (owner) membership can never be demoted or "
            "suspended. The tenant comes from the session context."
        ),
    },
    "tenant_invitation": {
        "fields": {
            "email": _s("Invitee email address (REQUIRED at create)."),
            "tenant_role": _enum_field(
                _TENANT_ROLES, "Tenant role the invitation grants (default member)."
            ),
            "expires_in_days": _interval_field(
                "Days until the invitation expires (1–30; default 7)."
            ),
        },
        "required_create": ("email",),
        "merge": (),
        "filters": {
            "email": _s("Filter invitations by invitee email."),
            "status": _s(
                "Filter by invitation status (pending, accepted, expired, revoked)."
            ),
        },
        "note": (
            "The acceptance token is NEVER returned to the assistant — it is revealed "
            "once in the Tenant Admin UI, which the assistant must state before the "
            "write. Revocation is the idempotent revoke tool (never a delete); "
            "accepting an invitation is a UI action. Invitation creation is still "
            "subject to the tenant's users quota."
        ),
    },
    "api_integration": {
        "fields": {
            "description": _s("Short description of the API integration."),
            "slug": _s(
                "URL-safe slug, unique per tenant across MCP servers and API "
                "integrations (REQUIRED at create; editable only while the "
                "integration has no specification or projected tools — immutable once "
                f"a specification is imported). Pattern: {_SLUG_PATTERN_HINT}. "
                "Reserved: system, decision, cc and their '-' prefixes."
            ),
            "spec_content": _s(
                "Initial OpenAPI 3.x JSON or YAML specification text (create, or "
                "update only while no version exists yet). Creates draft version 1 "
                "with the FULL operation catalogue, all operations unexposed. Invalid "
                "specs create nothing. Provide either spec_content or spec_source_url."
            ),
            "spec_format": _enum_field(
                ("json", "yaml"),
                "Format of spec_content/spec_source_url (optional; auto-detected when omitted).",
            ),
            "spec_source_url": _s(
                "Optional URL of an OpenAPI 3.x JSON/YAML specification to retrieve "
                "for the initial import (create, or update only while no version "
                "exists yet). Requires an absolute http/https URL with no embedded "
                "credentials; the URL is saved with version 1 so future upgrades can "
                "retrieve the latest specification from it. Provide either "
                "spec_content or spec_source_url."
            ),
            "operation_curation": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "version": _s(
                            "Version id or version_number to curate; defaults to the "
                            "latest editable version."
                        ),
                        "operation_key": _s(
                            "REQUIRED operation_key from the version catalogue."
                        ),
                        "is_selected": _bool_field(
                            "Expose (true) or hide (false) this operation in place — "
                            "never creates a version."
                        ),
                        "curated_description": _s(
                            "Curated tool description override (empty string clears "
                            "it). Omit to leave unchanged."
                        ),
                    },
                    "required": ["operation_key"],
                    "additionalProperties": False,
                },
                "description": (
                    "In-place curation/exposure edits (update only). Active-version "
                    "toggles project/unproject tools immediately; draft/inactive "
                    "versions store catalogue only; view-only inactive versions are "
                    "rejected."
                ),
            },
            "candidate_spec_content": _s(
                "Upgraded OpenAPI 3.x spec content (update only). Compared against the "
                "active version; saves a NEW non-active draft version ONLY when "
                "something changed, else returns 'No changes' and creates nothing. "
                "Invalid specs/collisions create nothing. Never activates automatically."
            ),
            "candidate_spec_format": _enum_field(
                ("json", "yaml"),
                "Format of candidate_spec_content/candidate_spec_source_url "
                "(optional; auto-detected when omitted).",
            ),
            "candidate_spec_source_url": _s(
                "Optional URL of an upgraded OpenAPI 3.x specification to retrieve "
                "(update only). Requires an absolute http/https URL with no embedded "
                "credentials; the URL is saved on the new version and inherited on "
                "later upgrades unless changed. Provide either candidate_spec_content "
                "or candidate_spec_source_url; never activates automatically."
            ),
            "candidate_curation": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "operation_key": _s("REQUIRED candidate operation_key."),
                        "is_selected": _bool_field(
                            "Expose the candidate operation (added operations default unexposed)."
                        ),
                        "curated_description": _s(
                            "Curated description override for the candidate version."
                        ),
                    },
                    "required": ["operation_key"],
                    "additionalProperties": False,
                },
                "description": (
                    "Candidate operation curation for the upgraded version; matching "
                    "operations copy forward exposure/descriptions, added operations "
                    "default unexposed."
                ),
            },
            "activate_version": _s(
                "Explicitly activate (or rollback to) a version by version id or "
                "version_number (update only). Requires at least one exposed operation "
                "with a description and an active usable session; demotes the current "
                "active version; never automatic."
            ),
            "discard_version": _s(
                "Discard an unactivated draft version by version id or version_number "
                "(update only). The active version can never be discarded."
            ),
            "activate_integration": _bool_field(
                "Activate the integration by activating its current version (update "
                "only) — equivalent to the UI Activate/Reactivate integration action; "
                "explicit only, never automatic."
            ),
            "deactivate_integration": _bool_field(
                "Deactivate the integration (update only): hide projected tools while "
                "preserving versions, grants and skill bindings. Reactivate with "
                "activate_integration or activate_version."
            ),
        },
        "get_fields": {
            "test_operation": {
                "type": "object",
                "properties": {
                    "version": _s(
                        "Version id or version_number to test; defaults to the active "
                        "version (else the latest version)."
                    ),
                    "operation_key": _s("REQUIRED operation_key from the version catalogue."),
                    "session_id": _s(
                        "Optional session id; defaults to the integration's default or "
                        "sole active session."
                    ),
                    "tool_input": _obj_field(
                        "Arguments matching the operation input schema."
                    ),
                },
                "required": ["operation_key"],
                "additionalProperties": False,
                "description": (
                    "Test one operation (draft, active or historical version) against "
                    "the configured API session and return the result/error in "
                    "'test_result'. Read-only diagnostic; creates no version and "
                    "requires no approval."
                ),
            },
        },
        "required_create": ("slug",),
        "create_only": (),
        "update_only": (
            "operation_curation",
            "candidate_spec_content",
            "candidate_spec_format",
            "candidate_spec_source_url",
            "candidate_curation",
            "activate_version",
            "discard_version",
            "activate_integration",
            "deactivate_integration",
        ),
        "merge": (),
        "note": (
            "API integration tools share the MCP tool registry under "
            "`<slug>____<operation>`. Initial import and upgrade save accept inline "
            "spec content OR a specification URL (spec_source_url / "
            "candidate_spec_source_url); the URL is saved on the version and inherited "
            "on later upgrades. `get_api_integration` accepts `test_operation` to try "
            "an operation (draft/active/historical) against the configured session "
            "and returns the result/error in `test_result`. Curation edits update a "
            "version IN PLACE and never create a version; a new version is created "
            "only when an upgraded spec actually changed; activation is the ONLY "
            "cutover and rollback is activating an older version; "
            "`activate_integration` / `deactivate_integration` mirror the UI "
            "lifecycle buttons; grants, bindings and sessions survive version "
            "switches. Session credential values are UI-only (configured indicators "
            "only). Deletion is not exposed. Every write requires the canonical "
            "preview + approval first: the preview must enumerate operation changes, "
            "the new-version summary (or 'No changes'), and for activation the "
            "version, exposed counts and the preserved bindings/sessions note."
        ),
    },
    "api_session": {
        "fields": {
            "description": _s("Short description of what this session is for."),
            "auth_type": _enum_field(
                _API_SESSION_AUTH_TYPES,
                "Authentication method (default api_key). oauth2 and passthrough are "
                "MCP-only and rejected for API sessions.",
            ),
            "credential_config": _obj_field(
                "Non-secret carrier metadata only. Presets: "
                "{in:'header', name:'Authorization', as_bearer:true} (Bearer — default "
                "UI preset), {in:'header', name:'X-API-Key'}, {in:'query', "
                "name:'api_key'}, or Advanced {in:'header', name:'<header>', "
                "value_template:'<text with {api_key}>'} (value_template MUST include "
                "{api_key} and never contains the secret). Also supports "
                "{in:'cookie', name:...}. Never put credential values here."
            ),
            "is_default": _bool_field(
                "Designate this as the integration's default session (at most one; a "
                "sole session is automatically default)."
            ),
            "is_active": _bool_field("Whether the session is active (default true)."),
        },
        "required_create": (),
        "merge": (),
        "note": (
            "Sessions belong to ONE API integration and are shared across all versions. "
            "CREDENTIAL VALUES ARE NOT ACCEPTED OR ECHOED — they are entered and rotated "
            "in the API Integrations UI and results report a configured indicator only. "
            "Omitting a credential on update preserves the stored value. Activation "
            "requires at least one active usable session with its required credentials "
            "configured."
        ),
    },
    "tenant_identity_provider": {
        "fields": {
            "provider_scope": _enum_field(
                _IDP_PROVIDER_SCOPES,
                "Which slot this provider fills for the session tenant "
                "(REQUIRED at create, immutable after create).",
            ),
            "provider_type": _enum_field(
                _IDP_PROVIDER_TYPES, "OIDC provider flavour (REQUIRED at create)."
            ),
            "display_name": _s(
                "Human-readable label (alternative key to the top-level name argument)."
            ),
            "issuer_url": _s(
                "OIDC issuer URL (REQUIRED at create). An invalid discovery document "
                "fails the write before anything is stored."
            ),
            "client_id": _s("Confidential OIDC client id (REQUIRED at create)."),
            "public_client_id": _s(
                "Public, browser-side OIDC client id used by the sign-in page "
                "(authorize + PKCE, no secret). Required for the 'user' scope; ignored "
                "for the 'agent' scope."
            ),
            "scopes": _s(
                "Space-delimited OIDC scopes (default 'openid profile email')."
            ),
            "default_tenant_role": _enum_field(
                _DEFAULT_TENANT_ROLES,
                "JIT default role granted on a user's FIRST OIDC sign-in; omit it to "
                "keep the tenant invitation-only.",
            ),
            "is_enabled": _bool_field(
                "Whether this provider slot is active (default true)."
            ),
            "client_secret": _s(
                "WRITE-ONLY OIDC client secret — encrypted at rest and NEVER echoed. "
                "Omit on update to PRESERVE the stored secret."
            ),
        },
        "required_create": (
            "provider_scope",
            "provider_type",
            "issuer_url",
            "client_id",
        ),
        "create_only": ("provider_scope",),
        "merge": (),
        "note": (
            "Only the SESSION tenant's own (tenant, scope) provider slot is "
            "addressable — another tenant's provider 404s exactly like a missing one. "
            "Writes hot-reload the OIDC registry for the affected slot; a provider of "
            "the platform/root console is out of reach."
        ),
    },
}


def _parent_reference_properties(spec: _ManagementFamilySpec) -> dict[str, Any]:
    """Typed ``id-or-name`` properties identifying a family's parent record.

    Empty for top-level families and for the tenant-scoped families (which are
    self-addressed from the request context and never accept a tenant id).
    """
    if spec.parent is None:
        return {}
    parent = spec.parent.display
    return {
        field: _s(
            f"Parent {parent} {_ID_OR_NAME} — resolved inside the session tenant "
            "before anything is written; an unknown or foreign parent fails with "
            "404 and no partial write."
        )
        for field in spec.parent.reference_fields
    }


def _apply_read_schemas(
    spec: _ManagementFamilySpec, decl: dict[str, Any], family_note: str = ""
) -> None:
    """Add parent references, filters and read-only children to list/get.

    Read tools keep their ``limit``/``offset`` (list) and ``id``/``name`` (get)
    arguments; declared filter properties are appended so a 28-family catalogue
    stays precise without inventing query names.
    """
    parent_props = _parent_reference_properties(spec)
    filters: dict[str, Any] = dict(decl.get("filters") or {})
    read_only_fields: dict[str, Any] = dict(decl.get("read_only_fields") or {})
    get_fields: dict[str, Any] = dict(decl.get("get_fields") or {})
    extra = {**parent_props, **filters, **read_only_fields}
    read_note = decl.get("read_note") or ""
    if parent_props and spec.parent is not None:
        read_note += (
            f" Scoped to the given {spec.parent.display}; omit it to read across "
            "every parent in the workspace."
        )
    if not extra and not get_fields and not read_note and not family_note:
        return
    for verb, name in (("list", f"list_{spec.plural}"), ("get", f"get_{spec.singular}")):
        tool = SystemToolRegistry.get(name)
        if tool is None:
            continue
        props = dict(extra)
        if verb == "get":
            props.update(get_fields)
        tool.parameters.setdefault("properties", {}).update(props)
        if read_note:
            tool.description = f"{tool.description} {read_note}"
        if family_note and family_note not in tool.description:
            tool.description = f"{tool.description} {family_note}"


def _apply_typed_management_schemas() -> None:
    """Mutate every registered management tool in place with its typed schema.

    Replaces the free-form ``data`` pass-through with the per-family typed
    declaration, keeps parent references on child families, adds read-tool
    filters / read-only children, and rewrites descriptions to state the full
    field set, required-vs-optional and additive-merge list semantics.
    In-place mutation keeps every ``mcp_hub_id`` and parity pair byte-stable.
    """
    for spec in _MANAGEMENT_RESOURCES:
        singular = spec.singular
        decl = _MANAGEMENT_DATA_FIELDS.get(singular)
        if decl is None:
            continue
        all_fields: dict[str, Any] = dict(decl.get("fields") or {})
        create_only = set(decl.get("create_only", ()))
        update_only = set(decl.get("update_only", ()))
        required_create = list(decl.get("required_create", ()))
        required_update = decl.get("required_update")
        merge_fields = decl.get("merge", ())
        merge_note = decl.get("merge_note") or ""
        update_note = decl.get("update_note") or ""
        family_note = decl.get("note") or ""
        parent_props = _parent_reference_properties(spec)

        for verb in ("create", "update"):
            tool = SystemToolRegistry.get(f"{verb}_{singular}")
            if tool is None:
                continue
            excluded = update_only if verb == "create" else create_only
            applicable = {
                field: schema
                for field, schema in all_fields.items()
                if field not in excluded
            }
            if parent_props:
                applicable = {**parent_props, **applicable}
            # ``description`` is a common top-level arg handled by the
            # generic registration; the handlers also accept it in data, so
            # keep it typed in data too (it already lives in all_fields).
            data_prop = tool.parameters.setdefault("properties", {}).setdefault(
                "data", {"type": "object"}
            )
            data_prop["type"] = "object"
            data_prop["properties"] = dict(applicable)
            data_prop["additionalProperties"] = False
            data_prop["description"] = (
                f"Field values for the {singular.replace('_', ' ')} — accepts ONLY the "
                "named properties listed; unknown fields are rejected with a structured "
                "error naming the accepted set."
            )
            if verb == "create" and required_create:
                data_prop["required"] = required_create
            if verb == "update" and required_update:
                tool.parameters["required"] = list(required_update)

            required_txt = ""
            if verb == "create" and required_create:
                required_txt = (
                    f" Required in data at create: {', '.join(required_create)}."
                )
            merge_txt = ""
            if merge_note:
                applicable_merges = [f for f in merge_fields if f in applicable]
                if applicable_merges:
                    merge_txt = f" Additive-merge list fields: {', '.join(applicable_merges)}."
                merge_txt += f" {merge_note}"
            extra_txt = update_note if (verb == "update" and update_note) else ""
            tool.description = (
                f"{tool.description} The data object accepts exactly these fields: "
                f"{', '.join(applicable)}.{required_txt} Each property is typed and "
                "described in the schema; enum properties list their allowed values; "
                "id/name reference fields accept a UUID or the entity's exact name "
                "(tenant-scoped; unknown value → 404, no partial write)."
                f"{merge_txt}{extra_txt}"
            )
            if family_note and family_note not in tool.description:
                tool.description = f"{tool.description} {family_note}"

        _apply_read_schemas(spec, decl, family_note)


_apply_typed_management_schemas()


# ═══════════════════════════════════════════════════════════════════════════
# Assistant meta tools — progressive tool disclosure (O(1) context)
# ═══════════════════════════════════════════════════════════════════════════
#
# Instead of loading every management tool schema into each assistant
# turn (~large payload), the conversational assistant context carries ONLY
# these constant meta tools:
#
#   invoke_management_tool      — dispatches to ANY registered management
#                                 tool through the existing management-tools
#                                 dispatch (permission parity re-enforced per
#                                 invocation against the signed-in user).
#   get_management_tool_schema  — full OpenAI schema for one tool, on demand.
#   list_management_tools       — cheap catalog (name + description +
#                                 permission requirement).
#   search_assistant_knowledge  — keyword search over the platform knowledge
#                                 corpus (app.services.agents.assistant_knowledge).
#
# The management execution tools stay registered and bound (they are what
# the wrapper dispatches to internally and what the parity map / resolve
# endpoint / external MCP clients use).  Meta tools carry NO parity — they
# never appear in the permission parity map.
#
# UUID allocation (continue the reserved system-tool block, decimal):
#   00000000-0000-0000-0000-000000000055  → invoke_management_tool
#   00000000-0000-0000-0000-000000000056  → get_management_tool_schema
#   00000000-0000-0000-0000-000000000057  → list_management_tools
#   00000000-0000-0000-0000-000000000058  → search_assistant_knowledge

_META_MANAGEMENT_TOOL_NAMES: tuple[str, ...] = (
    "invoke_management_tool",
    "get_management_tool_schema",
    "list_management_tools",
    "search_assistant_knowledge",
    # FIX-20261031-133253: the assistant MUST be able to pause for human
    # approval before any create/update — human_intervene is the 5th
    # always-loaded meta definition. It carries no parity (not a management
    # action) and routes to the existing CC /internal/system-tools/
    # human-intervene endpoint via the AR→CH system-tool path; the AR
    # wrapper already maps it to the LangGraph interrupt() HITL flow.
    "human_intervene",
)

_META_UUIDS: dict[str, str] = {
    "invoke_management_tool": "00000000-0000-0000-0000-000000000055",
    "get_management_tool_schema": "00000000-0000-0000-0000-000000000056",
    "list_management_tools": "00000000-0000-0000-0000-000000000057",
    "search_assistant_knowledge": "00000000-0000-0000-0000-000000000058",
}

SystemToolRegistry.register(SystemTool(
    name="invoke_management_tool",
    description=(
        "Invoke any registered Control Center management tool by name — e.g. "
        "create_skill, update_agent_type, list_model_configs. Pass the target "
        "tool_name and its args object (each tool's exact argument schema is "
        "available via get_management_tool_schema). Every invocation is "
        "authorized against the signed-in user's own permissions; deletion is "
        "not supported."
    ),
    parameters={
        "type": "object",
        "properties": {
            "tool_name": {
                "type": "string",
                "description": "Bare name of the management tool to invoke "
                "(see list_management_tools)",
            },
            "args": {
                "type": "object",
                "description": "Argument object for the target tool (see "
                "get_management_tool_schema for its exact schema)",
                "additionalProperties": True,
            },
        },
        "required": ["tool_name", "args"],
    },
    cc_endpoint_path="/api/v1/internal/management-tools/invoke_management_tool",
    mcp_hub_id=uuid.UUID(_META_UUIDS["invoke_management_tool"]),
    category="management",
    skill_name="invoke-management-tool",
    skill_description=(
        "Progressive-disclosure wrapper: executes any Control Center "
        "management tool by name with per-call permission parity."
    ),
    skill_instructions=(
        "Use this skill to run any Agents-menu management operation without "
        "loading every tool schema: pass the target management tool name and "
        "its arguments. Discover available tools with list_management_tools "
        "and inspect exact argument schemas with get_management_tool_schema "
        "before invoking an unfamiliar tool."
    ),
))

SystemToolRegistry.register(SystemTool(
    name="get_management_tool_schema",
    description=(
        "Return the full OpenAI function-calling schema (exact parameters) "
        "for one registered management tool, e.g. 'create_skill'. Call this "
        "before invoking an unfamiliar tool via invoke_management_tool."
    ),
    parameters={
        "type": "object",
        "properties": {
            "tool_name": {
                "type": "string",
                "description": "Bare name of the management tool (e.g. 'update_sop')",
            },
        },
        "required": ["tool_name"],
    },
    cc_endpoint_path="/api/v1/internal/management-tools/get_management_tool_schema",
    mcp_hub_id=uuid.UUID(_META_UUIDS["get_management_tool_schema"]),
    category="management",
))

SystemToolRegistry.register(SystemTool(
    name="list_management_tools",
    description=(
        "List the available Control Center management tools with a one-line "
        "description and the permission each requires "
        "(resource_type:action). Cheap catalog — use it to discover which "
        "management actions exist before invoking one. Pass an optional "
        "'keyword' (a resource family such as notification_channel, "
        "tenant_invitation, decision_model_provider, revoke, or a permission "
        "like agent::clients) to narrow the catalog to matching tools; omit it "
        "to list everything."
    ),
    parameters={
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": (
                    "Optional case-insensitive filter matched against the tool "
                    "name, description, resource family and permission string. "
                    "Omit for the full catalogue."
                ),
            },
        },
    },
    cc_endpoint_path="/api/v1/internal/management-tools/list_management_tools",
    mcp_hub_id=uuid.UUID(_META_UUIDS["list_management_tools"]),
    category="management",
))

SystemToolRegistry.register(SystemTool(
    name="search_assistant_knowledge",
    description=(
        "Search the Parthenon platform knowledge base for domain rules "
        "(agent-type composition, roles/identities, model availability, "
        "input/output types, MCP hub, naming rules, boundaries). Use this "
        "before performing management actions whose platform rules you are "
        "unsure about."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Natural-language query, e.g. 'how do I attach "
                "MCP tools to an agent type'",
            },
            "top_k": {
                "type": "integer",
                "description": "Maximum number of rule entries to return (default 3)",
            },
        },
        "required": ["query"],
    },
    cc_endpoint_path="/api/v1/internal/management-tools/search_assistant_knowledge",
    mcp_hub_id=uuid.UUID(_META_UUIDS["search_assistant_knowledge"]),
    category="management",
))

# ── Meta-tool registry accessor ─────────────────────────────────────────────


def _get_meta_tool_names(cls: type[SystemToolRegistry]) -> frozenset[str]:
    """Return the bare names of the assistant meta (progressive-disclosure) tools.

    These are the CONSTANT, small set of tool definitions the conversational
    assistant carries in context instead of all management execution schemas.
    They carry no parity mapping and never appear in ``get_parity_map()``.
    """
    return frozenset(_META_MANAGEMENT_TOOL_NAMES)


SystemToolRegistry.get_meta_tool_names = classmethod(_get_meta_tool_names)  # type: ignore[attr-defined]
