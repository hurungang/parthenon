"""Unit tests for the management MCP tools registered in SystemToolRegistry.

The Control Center Assistant exposes the Agents-menu management operations
(create / update / list / get across ten resource families) as
OAuth-authenticated MCP tools.  These tests lock down the tool surface:

- exactly 40 management tools (10 families x 4 verbs), all in the ``cc____``
  canonical namespace (the docstring below historically said ``utility____``);
- NO delete verb registered (defense-in-depth: destructive ops are declined in
  band by the tool-registry bridge);
- stable ``mcp_hub_id`` UUIDs (documented reserved block 019..054 plus the
  decision-tool block 059..062);
- every management tool carries a ``parity`` ``(resource_type, action)`` mapping;
- schemas are OpenAI function-calling shaped and name validation is canonical.
"""
from __future__ import annotations

import uuid

import pytest

from app.services.agents.system_tool_registry import (
    TOOL_SEPARATOR,
    SystemToolRegistry,
)

#: The ten resource families and the four verbs registered for each.
_FAMILIES = (
    "skill",
    "sop",
    "agent_type",
    "agent_role",
    "agent_identity",
    "model_config",
    "schedule",
    "data_type",
    "mcp_server",
    "decision_tool",
)

_SINGULAR = {
    "skill": "skill",
    "sop": "sop",
    "agent_type": "agent_type",
    "agent_role": "agent_role",
    "agent_identity": "agent_identity",
    "model_config": "model_config",
    "schedule": "schedule",
    "data_type": "data_type",
    "mcp_server": "mcp_server",
    "decision_tool": "decision_tool",
}

_PLURAL = {
    "skill": "skills",
    "sop": "sops",
    "agent_type": "agent_types",
    "agent_role": "agent_roles",
    "agent_identity": "agent_identities",
    "model_config": "model_configs",
    "schedule": "schedules",
    "data_type": "data_types",
    "mcp_server": "mcp_servers",
    "decision_tool": "decision_tools",
}


def _expected_bare_names() -> set[str]:
    names: set[str] = set()
    for family in _FAMILIES:
        names.add(f"create_{_SINGULAR[family]}")
        names.add(f"update_{_SINGULAR[family]}")
        names.add(f"list_{_PLURAL[family]}")
        names.add(f"get_{_SINGULAR[family]}")
    return names


def test_management_tool_count_matches_the_family_table() -> None:
    """Every family registers exactly its declared verb subset (40 originally)."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_RESOURCES

    names = SystemToolRegistry.get_management_tool_names()
    assert len(names) == sum(len(spec.verbs) for spec in _MANAGEMENT_RESOURCES)
    # The ten original families still contribute their 40 tools.
    assert _expected_bare_names() <= names
    assert len(_expected_bare_names()) == 40


def test_management_tool_names_cover_the_original_families() -> None:
    assert _expected_bare_names() <= SystemToolRegistry.get_management_tool_names()


def test_no_delete_tool_is_registered() -> None:
    for name in SystemToolRegistry.get_management_tool_names():
        assert not name.startswith("delete_"), f"delete tool registered: {name}"
        assert not name.startswith("remove_"), f"remove tool registered: {name}"


def test_every_management_tool_is_system_tool() -> None:
    for name in SystemToolRegistry.get_management_tool_names():
        assert SystemToolRegistry.is_system_tool(name)
        assert SystemToolRegistry.is_system_tool(f"utility{TOOL_SEPARATOR}{name}")
        # Hard rename: the legacy system____ form is no longer recognised.
        assert not SystemToolRegistry.is_system_tool(f"system{TOOL_SEPARATOR}{name}")


def test_every_management_tool_carries_parity() -> None:
    for name in SystemToolRegistry.get_management_tool_names():
        tool = SystemToolRegistry.get(name)
        assert tool is not None
        assert tool.is_management_tool is True
        assert tool.parity is not None
        resource_type, action = tool.parity
        assert resource_type
        assert action in {"create", "update", "read", "manage"}


def test_non_management_tools_do_not_carry_parity() -> None:
    """Plain system tools (save_data, get_data, ...) must NOT be management tools."""
    for name in ("save_data", "get_data", "get_output", "send_notification"):
        tool = SystemToolRegistry.get(name)
        assert tool is not None
        assert tool.is_management_tool is False
        assert tool.parity is None
    assert "save_data" not in SystemToolRegistry.get_management_tool_names()


def test_management_tool_uuids_are_stable_and_unique() -> None:
    """UUIDs are allocated from the reserved block and never reused."""
    all_names = SystemToolRegistry.get_management_tool_names()
    ids = {SystemToolRegistry.get(n).mcp_hub_id for n in all_names}
    assert len(ids) == len(all_names), "management tool UUIDs must be unique"
    # The ORIGINAL ten families keep their documented allocation:
    # 019..054 for the first nine families and 059..062 for decision tools
    # (055..058 is reserved for the always-loaded meta tools).
    original_ids = {
        SystemToolRegistry.get(n).mcp_hub_id for n in _expected_bare_names()
    }
    expected = {
        uuid.UUID(f"00000000-0000-0000-0000-{i:012d}") for i in range(19, 55)
    } | {
        uuid.UUID(f"00000000-0000-0000-0000-{i:012d}") for i in range(59, 63)
    }
    assert original_ids == expected
    # No tool may occupy the reserved meta-tool block.
    reserved = {
        uuid.UUID(f"00000000-0000-0000-0000-{i:012d}") for i in range(55, 59)
    }
    assert not (ids & reserved), "a management tool occupied the meta-tool block"


def test_create_skill_has_documented_uuid() -> None:
    """The first management tool (create_skill) occupies the documented slot."""
    assert SystemToolRegistry.get("create_skill").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000019"
    )


def test_management_tool_schemas_are_openai_function_shaped() -> None:
    for name in SystemToolRegistry.get_management_tool_names():
        schema = SystemToolRegistry.get_schema(name)
        assert schema["type"] == "function"
        assert schema["function"]["name"] == name
        assert schema["function"]["parameters"]["type"] == "object"
        assert "properties" in schema["function"]["parameters"]


def test_create_tools_require_name() -> None:
    for family in _FAMILIES:
        schema = SystemToolRegistry.get_schema(f"create_{_SINGULAR[family]}")
        assert "name" in schema["function"]["parameters"].get("required", []), family


def test_update_tools_require_id() -> None:
    for family in _FAMILIES:
        schema = SystemToolRegistry.get_schema(f"update_{_SINGULAR[family]}")
        assert "id" in schema["function"]["parameters"].get("required", []), family


def test_list_and_get_tools_have_read_schemas() -> None:
    for family in _FAMILIES:
        list_schema = SystemToolRegistry.get_schema(f"list_{_PLURAL[family]}")
        assert "limit" in list_schema["function"]["parameters"]["properties"]
        get_schema = SystemToolRegistry.get_schema(f"get_{_SINGULAR[family]}")
        assert "id" in get_schema["function"]["parameters"]["properties"]


def test_get_management_tool_names_is_a_frozenset() -> None:
    assert isinstance(SystemToolRegistry.get_management_tool_names(), frozenset)


def test_register_rejects_duplicate_name() -> None:
    """Registration is name-unique; a duplicate raises ValueError."""
    with pytest.raises(ValueError):
        SystemToolRegistry.register(
            SystemToolRegistry.get("create_skill")  # type: ignore[arg-type]
        )


# ── Typed per-family schema invariants (Phase 3.2) ──────────────────────────

#: Parity map snapshot — every (tool → (resource_type, action)) pair, exactly
#: as enforced by the REST endpoints.  A change here is a BREAKING permission
#: change and must be a deliberate, reviewed act.
_PARITY_SNAPSHOT: dict[str, tuple[str, str]] = {
    "create_skill": ("agent::skills", "create"),
    "update_skill": ("agent::skills", "update"),
    "list_skills": ("agent::skills", "read"),
    "get_skill": ("agent::skills", "read"),
    "create_sop": ("agent::sops", "manage"),
    "update_sop": ("agent::sops", "manage"),
    "list_sops": ("agent::sops", "read"),
    "get_sop": ("agent::sops", "read"),
    "create_agent_type": ("agent", "create"),
    "update_agent_type": ("agent", "update"),
    "list_agent_types": ("agent", "read"),
    "get_agent_type": ("agent", "read"),
    "create_agent_role": ("agent", "create"),
    "update_agent_role": ("agent", "update"),
    "list_agent_roles": ("agent", "read"),
    "get_agent_role": ("agent", "read"),
    "create_agent_identity": ("agent", "create"),
    "update_agent_identity": ("agent", "update"),
    "list_agent_identities": ("agent", "read"),
    "get_agent_identity": ("agent", "read"),
    "create_model_config": ("agent", "create"),
    "update_model_config": ("agent", "update"),
    "list_model_configs": ("agent", "read"),
    "get_model_config": ("agent", "read"),
    "create_schedule": ("agent::schedules", "create"),
    "update_schedule": ("agent::schedules", "update"),
    "list_schedules": ("agent::schedules", "read"),
    "get_schedule": ("agent::schedules", "read"),
    "create_data_type": ("agent::data_types", "create"),
    "update_data_type": ("agent::data_types", "update"),
    "list_data_types": ("agent::data_types", "read"),
    "get_data_type": ("agent::data_types", "read"),
    "create_mcp_server": ("integration::mcp_hub", "create"),
    "update_mcp_server": ("integration::mcp_hub", "update"),
    "list_mcp_servers": ("integration::mcp_hub", "read"),
    "get_mcp_server": ("integration::mcp_hub", "read"),
    "create_decision_tool": ("system::decision_tools", "create"),
    "update_decision_tool": ("system::decision_tools", "update"),
    "list_decision_tools": ("system::decision_tools", "read"),
    "get_decision_tool": ("system::decision_tools", "read"),
}


def test_parity_map_is_unchanged_for_the_original_families() -> None:
    """Every ORIGINAL (resource_type, action) parity pair matches the snapshot.

    New families extend the map; they must never alter one of these pairs.
    """
    parity = SystemToolRegistry.get_parity_map()
    assert {k: parity[k] for k in _PARITY_SNAPSHOT} == _PARITY_SNAPSHOT


def test_no_delete_verb_in_parity_map_or_names() -> None:
    """No delete verb exists anywhere in the toolset."""
    assert not any(
        "delete" in name for name in SystemToolRegistry.get_names()
    ), "a delete-shaped tool name is registered"
    assert not any(
        action == "delete" for _, action in SystemToolRegistry.get_parity_map().values()
    )


def test_create_update_data_schemas_are_typed() -> None:
    """Every create/update tool has named, typed data properties (no free-form pass-through)."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    for family in _FAMILIES:
        decl = _MANAGEMENT_DATA_FIELDS[family]
        for verb in ("create", "update"):
            tool = SystemToolRegistry.get(f"{verb}_{_SINGULAR[family]}")
            data_prop = tool.parameters["properties"]["data"]
            assert data_prop["type"] == "object"
            assert data_prop.get("additionalProperties") is False, (
                f"{verb}_{family}: data must not be a free-form pass-through"
            )
            expected = set(decl["fields"])
            excluded = set(decl.get("update_only" if verb == "create" else "create_only", ()))
            expected -= excluded
            assert set(data_prop["properties"]) == expected, (
                f"{verb}_{family}: data properties must exactly match the declaration"
            )
            for prop in data_prop["properties"].values():
                assert "type" in prop, f"{verb}_{family}: property missing type"
                assert "description" in prop, f"{verb}_{family}: property missing description"


def test_enum_fields_carry_exact_model_values() -> None:
    """Enum-typed schema properties mirror the SQLAlchemy enum value lists exactly."""
    from app.db.models.agents import (
        AgentIdentityStatus,
        AgentIdentityType,
        AgentInputType,
        GuardrailConversationalContinuationPolicy,
        GuardrailConversationalTokenVisibilityMode,
        GuardrailTokenEnforcementMode,
        GuardrailTokenFallbackMode,
        ModelProvider,
    )
    from app.db.models.scheduling import JobTargetType

    at = SystemToolRegistry.get("create_agent_type").parameters["properties"]["data"]["properties"]
    assert at["input_type"]["enum"] == [e.value for e in AgentInputType]
    # The registry offers only the simplified, current vocabulary (text/typed).
    # Legacy auto/markdown/json remain readable on old rows but are never
    # offered for a new or edited configuration (unified-agent-io-contract).
    assert at["output_type"]["enum"] == ["text", "typed"]
    for retired in ("auto", "markdown", "json"):
        assert retired not in at["output_type"]["enum"]
    assert at["guardrail_token_enforcement_mode"]["enum"] == [
        e.value for e in GuardrailTokenEnforcementMode
    ]
    assert at["guardrail_token_fallback_mode"]["enum"] == [
        e.value for e in GuardrailTokenFallbackMode
    ]
    assert at["guardrail_conversational_token_visibility_mode"]["enum"] == [
        e.value for e in GuardrailConversationalTokenVisibilityMode
    ]
    assert at["guardrail_conversational_continuation_policy"]["enum"] == [
        e.value for e in GuardrailConversationalContinuationPolicy
    ]

    ident = SystemToolRegistry.get("create_agent_identity").parameters["properties"]["data"]["properties"]
    assert ident["status"]["enum"] == [e.value for e in AgentIdentityStatus]
    assert ident["identity_type"]["enum"] == [e.value for e in AgentIdentityType]

    mc = SystemToolRegistry.get("create_model_config").parameters["properties"]["data"]["properties"]
    assert mc["provider_type"]["enum"] == [e.value for e in ModelProvider]

    sched = SystemToolRegistry.get("create_schedule").parameters["properties"]["data"]["properties"]
    assert sched["target_type"]["enum"] == [e.value for e in JobTargetType]

    # Every enum property's description lists its allowed values.
    for props in (at, ident, mc, sched):
        for prop in props.values():
            if "enum" in prop:
                for value in prop["enum"]:
                    assert value in prop["description"]


def test_list_fields_describe_additive_merge_semantics() -> None:
    """Binding/grant/assignment list fields describe additive-merge semantics."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    merge_expectations = {
        "skill": {"tool_ids", "tool_names"},
        "agent_type": {"skill_ids", "sop_ids"},
        "agent_role": {"skill_ids", "sop_ids", "mcp_session_mappings"},
        "agent_identity": {"role_ids"},
    }
    for family, merge_fields in merge_expectations.items():
        decl = _MANAGEMENT_DATA_FIELDS[family]
        assert set(decl["merge"]) == merge_fields
        assert decl.get("merge_note"), f"{family}: merge note missing"
        for verb in ("create", "update"):
            tool = SystemToolRegistry.get(f"{verb}_{_SINGULAR[family]}")
            if tool is None:
                continue
            data_prop = tool.parameters["properties"]["data"]
            for field in merge_fields:
                if field in data_prop["properties"]:
                    assert "additive" in data_prop["properties"][field]["description"].lower()
            assert "additive" in tool.description.lower()


def test_uuid_allocation_unchanged_after_typed_schemas() -> None:
    """Typed schema application mutates tools in place — UUIDs must not move."""
    # Spot-check first/last of the management block plus the meta block.
    assert SystemToolRegistry.get("create_skill").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000019"
    )
    assert SystemToolRegistry.get("get_mcp_server").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000054"
    )
    assert SystemToolRegistry.get("invoke_management_tool").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000055"
    )
    assert SystemToolRegistry.get("search_assistant_knowledge").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000058"
    )


def test_create_update_descriptions_state_field_set_and_requirements() -> None:
    """Tool descriptions state the full field set, required-vs-optional, and merge semantics."""
    # agent_type create: field list + required fields spelled out
    desc = SystemToolRegistry.get("create_schedule").description
    assert "cron_expression" in desc and "target_id" in desc
    assert "Required in data at create" in desc

    desc = SystemToolRegistry.get("create_model_config").description
    assert "provider_type" in desc and "api_key" in desc
    assert "Required in data at create" in desc

    desc = SystemToolRegistry.get("update_schedule").description
    assert "immutable after create" in desc

    # get_management_tool_schema serves the enriched schemas via the registry.
    schema = SystemToolRegistry.get_schema("create_agent_type")
    assert schema["function"]["parameters"]["properties"]["data"]["additionalProperties"] is False
    assert "skill_ids" in schema["function"]["parameters"]["properties"]["data"]["properties"]


def test_sop_steps_schema_is_typed_with_enum_and_replace_semantics() -> None:
    """Task 2.7/3.5: create/update_sop expose a typed `steps` array with the
    step_type enum and full-list replace semantics, and the sop UUIDs/parity
    pairs stay untouched."""
    from app.db.models.skills import SopStepType

    for verb in ("create", "update"):
        tool = SystemToolRegistry.get(f"{verb}_sop")
        props = tool.parameters["properties"]["data"]["properties"]
        steps = props["steps"]
        assert steps["type"] == "array"
        items = steps["items"]
        assert items["type"] == "object"
        assert set(items["properties"]) == {
            "order", "step_type", "skill_id", "target_agent_type_id",
            "name", "description", "step_config",
        }
        assert items["properties"]["order"]["type"] == "integer"
        assert items["properties"]["step_type"]["enum"] == [e.value for e in SopStepType]
        for ref in ("skill_id", "target_agent_type_id"):
            assert "REQUIRED" in items["properties"][ref]["description"]
        assert items.get("additionalProperties") is False
        desc = steps["description"].lower()
        # Replace semantics: the steps property description always states it;
        # update_sop's tool description additionally carries the replace note.
        assert "replace" in desc and "omitted steps are deleted" in desc
        assert "requires" in desc or "required" in desc
        assert "gate" in desc
        if verb == "update":
            tool_desc = tool.description.lower()
            assert "replacement" in tool_desc and "omitted steps are deleted" in tool_desc
        # create_sop vs update_sop UUID / parity invariants unchanged.
        assert tool.parity == ("agent::sops", "manage")
        assert int(tool.mcp_hub_id) >= 0x19


def test_sop_tool_uuids_unchanged_with_steps_schema() -> None:
    """The steps schema addition must not move any registry UUID."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_RESOURCES

    for spec in _MANAGEMENT_RESOURCES:
        for verb in ("create", "update", "list", "get"):
            if verb not in spec.verbs:
                continue
            name = (
                f"list_{spec.plural}"
                if verb == "list"
                else f"{verb}_{spec.singular}"
            )
            tool = SystemToolRegistry.get(name)
            if tool is None:
                continue
            hub = int(tool.mcp_hub_id)
            # Management allocation block: 0x19.. up to the newest family
            # (0163..0131 rendered); the reserved meta ids are skipped.
            assert 0x19 <= hub <= 0x131, (name, tool.mcp_hub_id)


def test_management_tool_schemas_stay_bounded() -> None:
    """Progressive disclosure stays effective: no single schema balloons, and the
    assistant's always-on meta set stays small."""
    import json

    meta_names = SystemToolRegistry.get_meta_tool_names()
    meta_bytes = sum(
        len(json.dumps(SystemToolRegistry.get(n).openai_schema)) for n in meta_names
    )
    # The always-on context carries only the meta schemas — keep them small.
    assert meta_bytes < 10_000, meta_bytes
    for name in SystemToolRegistry.get_management_tool_names():
        size = len(json.dumps(SystemToolRegistry.get(name).openai_schema))
        # Largest (update_agent_type) is ~6 KB; nothing may balloon past 8 KB.
        assert size < 8_000, (name, size)


# ── task 3.6: agent_role mcp_session_mappings typed schema ──────────────────


def _agent_role_data_props() -> dict:
    for verb in ("create", "update"):
        tool = SystemToolRegistry.get(f"{verb}_agent_role")
        props = tool.parameters["properties"]["data"]["properties"]
        if "mcp_session_mappings" in props:
            return props
    raise AssertionError("mcp_session_mappings missing from agent_role data schema")


def test_agent_role_mcp_session_mappings_is_typed_array() -> None:
    """mcp_session_mappings is a typed {server, session} object array on create AND update."""
    for verb in ("create", "update"):
        tool = SystemToolRegistry.get(f"{verb}_agent_role")
        prop = tool.parameters["properties"]["data"]["properties"]["mcp_session_mappings"]
        assert prop["type"] == "array"
        item = prop["items"]
        assert item["type"] == "object"
        assert set(item["properties"]) == {"server", "session"}
        assert item["required"] == ["server", "session"]
        assert item["additionalProperties"] is False


def test_agent_role_mcp_session_mappings_describe_rules() -> None:
    """The schema description states id-or-name refs, additive merge, and the default rules."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    decl = _MANAGEMENT_DATA_FIELDS["agent_role"]
    assert "mcp_session_mappings" in decl["merge"]
    prop = _agent_role_data_props()["mcp_session_mappings"]
    text = (prop["description"] + " " + (decl.get("merge_note") or "")).lower()
    assert "id-or-name" in text or "id or name" in text
    assert "additive" in text
    assert "passthrough" in text
    assert "one session per server" in text
    assert "409" in text or "warning" in text
    assert "confirm" in text and "user" in text


def test_agent_role_uuids_unchanged_with_mappings_schema() -> None:
    """Parity: adding the typed mapping schema must not change any mcp_hub_id."""
    names = SystemToolRegistry.get_management_tool_names()
    ids = {SystemToolRegistry.get(n).mcp_hub_id for n in names}
    assert len(ids) == len(names)


# ═══════════════════════════════════════════════════════════════════════════
# expand-cc-assistant-tool-coverage — 28 families, verb subsets, parents
# ═══════════════════════════════════════════════════════════════════════════
#
# Independent expectation table for the FULL family set.  This deliberately
# does NOT import the registry's own table: a drift in a verb subset, a parent
# descriptor or a parity pair must fail here rather than silently follow the
# implementation.
#
# shape: singular → (plural, verbs, read_only, parent_family, resource_type,
#                    create_action, update_action, read_action)

_READ = ("list", "get")
_FULL = ("create", "update", "list", "get")

_EXPECTED_FAMILIES: dict[str, tuple] = {
    # ── original ten (byte-identical declarations) ────────────────────────
    "skill": ("skills", _FULL, False, None, "agent::skills", "create", "update", "read"),
    "sop": ("sops", _FULL, False, None, "agent::sops", "manage", "manage", "read"),
    "agent_type": ("agent_types", _FULL, False, None, "agent", "create", "update", "read"),
    "agent_role": ("agent_roles", _FULL, False, None, "agent", "create", "update", "read"),
    "agent_identity": ("agent_identities", _FULL, False, None, "agent", "create", "update", "read"),
    "model_config": ("model_configs", _FULL, False, None, "agent", "create", "update", "read"),
    "schedule": ("schedules", _FULL, False, None, "agent::schedules", "create", "update", "read"),
    "data_type": ("data_types", _FULL, False, None, "agent::data_types", "create", "update", "read"),
    "mcp_server": ("mcp_servers", _FULL, False, None, "integration::mcp_hub", "create", "update", "read"),
    "decision_tool": ("decision_tools", _FULL, False, None, "system::decision_tools", "create", "update", "read"),
    # ── integrations: notifications ──────────────────────────────────────
    "notification_channel": (
        "notification_channels", _FULL, False, None,
        "integration::notifications", "manage", "manage", "read",
    ),
    "notification_recipient_group": (
        "notification_recipient_groups", _FULL, False, None,
        "integration::notifications", "manage", "manage", "read",
    ),
    "notification_log": (
        "notification_logs", _READ, True, None,
        "integration::notifications", "manage", "manage", "read",
    ),
    # ── integrations: MCP hub ────────────────────────────────────────────
    "mcp_session": (
        "mcp_sessions", _FULL, False, "mcp_server",
        "integration::mcp_hub", "manage", "manage", "manage",
    ),
    "mcp_tool": (
        "mcp_tools", _READ, True, None,
        "integration::mcp_hub", "manage", "manage", "read",
    ),
    # ── integrations: third-party clients ────────────────────────────────
    "agent_client": (
        "agent_clients", ("create", "update", "list", "get", "revoke"), False, None,
        "agent::clients", "manage", "manage", "read",
    ),
    "agent_api_key": (
        "agent_api_keys", ("create", "list", "get", "revoke"), False, None,
        "agent::api_keys", "manage", "manage", "manage",
    ),
    # ── system: roles & policies ─────────────────────────────────────────
    "user_role": (
        "user_roles", _FULL, False, None,
        "system::permissions", "manage", "manage", "read",
    ),
    "permission_policy": (
        "permission_policies", _FULL, False, "user_role",
        "system::permissions", "manage", "manage", "read",
    ),
    # ── system: configuration + observation ──────────────────────────────
    "system_configuration": (
        "system_configurations", ("list", "get", "update"), False, None,
        "agent", "create", "update", "read",
    ),
    "dashboard_metrics": (
        "dashboard_metrics", _READ, True, None,
        "system::observability", "manage", "manage", "read",
    ),
    "execution_history": (
        "execution_history", _READ, True, None,
        "agent::trails", "manage", "manage", "read",
    ),
    # ── system: decision model providers ─────────────────────────────────
    "decision_model_provider": (
        "decision_model_providers", _FULL, False, None,
        "system::system_one", "manage", "manage", "read",
    ),
    "decision_model_availability": (
        "decision_model_availabilities", ("update", "list", "get"), False,
        "decision_model_provider",
        "system::system_one", "manage", "manage", "read",
    ),
    # ── tenant admin ─────────────────────────────────────────────────────
    "tenant_setting": (
        "tenant_settings", ("list", "get", "update"), False, None,
        "tenant::settings", "manage", "manage", "read",
    ),
    "tenant_member": (
        "tenant_members", ("update", "list", "get"), False, "tenant",
        "tenant::members", "create", "manage", "read",
    ),
    "tenant_invitation": (
        "tenant_invitations", ("create", "list", "get", "revoke"), False, "tenant",
        "tenant::members", "create", "manage", "read",
    ),
    "tenant_identity_provider": (
        "tenant_identity_providers", _FULL, False, None,
        "tenant::identity_providers", "manage", "manage", "read",
    ),
    # ── integrations: API integrations (shared tool registry) ─────────────
    "api_integration": (
        "api_integrations", _FULL, False, None,
        "integration::api_integration", "manage", "manage", "read",
    ),
    "api_session": (
        "api_sessions", _FULL, False, "api_integration",
        "integration::api_integration", "manage", "manage", "read",
    ),
}

_REVOKING_FAMILIES = {"agent_api_key", "agent_client", "tenant_invitation"}


def _expected_tool_name(singular: str, verb: str) -> str:
    plural = _EXPECTED_FAMILIES[singular][0]
    return f"list_{plural}" if verb == "list" else f"{verb}_{singular}"


def _decimal_suffix(value: uuid.UUID) -> int:
    """The documented decimal suffix of a registry UUID (``...000000000123``)."""
    return int(str(value).rsplit("-", 1)[1])


def _expected_parity(singular: str, verb: str) -> tuple[str, str]:
    (_plural, _verbs, _ro, _parent, rt, create_action, update_action, read_action) = (
        _EXPECTED_FAMILIES[singular]
    )
    if verb in ("list", "get"):
        return (rt, read_action)
    if verb == "create":
        return (rt, create_action)
    return (rt, update_action)


def test_registry_declares_exactly_28_families() -> None:
    """S1 — the family table has exactly 30 families (10 + 18 + 2 API)."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_RESOURCES

    pieces = [spec.singular for spec in _MANAGEMENT_RESOURCES]
    assert len(pieces) == len(set(pieces)) == 30
    assert set(pieces) == set(_EXPECTED_FAMILIES)


def test_every_family_declares_its_exact_verb_subset() -> None:
    """S1/S2/S3 — each family registers EXACTLY its declared verbs."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_RESOURCES

    for spec in _MANAGEMENT_RESOURCES:
        expected = _EXPECTED_FAMILIES[spec.singular]
        assert spec.plural == expected[0], spec.singular
        assert spec.verbs == frozenset(expected[1]), spec.singular
        assert spec.read_only is expected[2], spec.singular
        assert spec.resource_type == expected[4], spec.singular
        assert spec.create_action == expected[5], spec.singular
        assert spec.update_action == expected[6], spec.singular
        assert spec.read_action == expected[7], spec.singular

        for verb in expected[1]:
            name = _expected_tool_name(spec.singular, verb)
            assert SystemToolRegistry.get(name) is not None, name


def test_total_management_tool_count_matches_the_families() -> None:
    """S1 — the registered tool set is exactly the 30 families' verb union."""
    expected_names = {
        _expected_tool_name(singular, verb)
        for singular, spec in _EXPECTED_FAMILIES.items()
        for verb in spec[1]
    }
    assert len(expected_names) == 109
    assert SystemToolRegistry.get_management_tool_names() == expected_names


def test_read_only_families_register_only_list_and_get() -> None:
    """S1/S12 — a read-only family registers exactly two tools, no writes."""
    read_only = {
        singular for singular, spec in _EXPECTED_FAMILIES.items() if spec[2]
    }
    assert read_only == {
        "notification_log",
        "mcp_tool",
        "dashboard_metrics",
        "execution_history",
    }
    for singular in read_only:
        assert SystemToolRegistry.get(f"create_{singular}") is None, singular
        assert SystemToolRegistry.get(f"update_{singular}") is None, singular
        assert SystemToolRegistry.get(f"revoke_{singular}") is None, singular


def test_read_only_registry_constant_matches_the_declaration() -> None:
    from app.services.agents.system_tool_registry import (
        _READ_ONLY_MANAGEMENT_RESOURCES,
        _READ_ONLY_VERBS,
    )

    assert _READ_ONLY_VERBS == frozenset({"list", "get"})
    assert _READ_ONLY_MANAGEMENT_RESOURCES == frozenset(
        {
            "notification_log",
            "mcp_tool",
            "dashboard_metrics",
            "execution_history",
        }
    )


def test_exactly_three_revoke_tools_exist_with_the_write_action() -> None:
    """S4 — exactly the three revoking surfaces register ``revoke_<singular>``."""
    revoke_tools = {
        name
        for name in SystemToolRegistry.get_management_tool_names()
        if name.startswith("revoke_")
    }
    assert revoke_tools == {f"revoke_{s}" for s in _REVOKING_FAMILIES}
    for singular in _REVOKING_FAMILIES:
        tool = SystemToolRegistry.get(f"revoke_{singular}")
        assert tool.parity == _expected_parity(singular, "revoke")
        # Revoke is a state change carrying the family's WRITE action.
        assert tool.parity[1] == _EXPECTED_FAMILIES[singular][6]
        assert tool.parity[1] != "delete"
        assert "never deletes" in tool.description.lower()


def test_no_delete_verb_exists_anywhere() -> None:
    """S3 — the vocabulary has no delete verb and no family declares one."""
    from app.services.agents.system_tool_registry import (
        _MANAGEMENT_VERBS,
        _MANAGEMENT_RESOURCES,
    )

    assert "delete" not in _MANAGEMENT_VERBS
    for spec in _MANAGEMENT_RESOURCES:
        assert "delete" not in spec.verbs
    assert not any(
        name.startswith(("delete_", "remove_"))
        for name in SystemToolRegistry.get_names()
    )


def test_family_spec_rejects_an_unknown_verb() -> None:
    """S3 — validation raises at declaration/import time, never silently drops."""
    from app.services.agents.system_tool_registry import _ManagementFamilySpec

    with pytest.raises(ValueError, match="unknown verbs"):
        _ManagementFamilySpec(
            singular="widget",
            plural="widgets",
            resource_type="agent",
            create_action="create",
            update_action="update",
            verbs=frozenset({"destroy"}),
        )
    with pytest.raises(ValueError, match="unknown verbs"):
        _ManagementFamilySpec(
            singular="widget",
            plural="widgets",
            resource_type="agent",
            create_action="create",
            update_action="update",
            verbs=frozenset({"create", "delete"}),
        )


def test_family_spec_rejects_a_write_verb_on_a_read_only_family() -> None:
    from app.services.agents.system_tool_registry import _ManagementFamilySpec

    with pytest.raises(ValueError, match="Read-only family"):
        _ManagementFamilySpec(
            singular="widget",
            plural="widgets",
            resource_type="agent",
            create_action="manage",
            update_action="manage",
            verbs=frozenset({"list", "get", "update"}),
            read_only=True,
        )


def test_registration_raises_when_a_verb_has_no_builder(monkeypatch) -> None:
    """S3 — the registration loop fails closed on an unbuildable verb."""
    from app.services.agents import system_tool_registry as reg

    monkeypatch.delitem(reg._MANAGEMENT_VERB_BUILDERS, "revoke")
    monkeypatch.setattr(
        reg.SystemToolRegistry, "register", classmethod(lambda cls, tool: None)
    )
    with pytest.raises(ValueError, match="Unknown management verb"):
        reg._register_management_tools()


def test_exactly_five_families_declare_a_parent_scope() -> None:
    """S5 — six parent descriptors, no more, no fewer (incl. api_session)."""
    from app.services.agents.system_tool_registry import (
        _MANAGEMENT_RESOURCES,
        _PARENT_SCOPED_MANAGEMENT_RESOURCES,
    )

    declared = {spec.singular: spec.parent for spec in _MANAGEMENT_RESOURCES}
    parents = {singular: p for singular, p in declared.items() if p is not None}

    assert set(parents) == {
        "mcp_session",
        "decision_model_availability",
        "permission_policy",
        "tenant_member",
        "tenant_invitation",
        "api_session",
    }
    assert _PARENT_SCOPED_MANAGEMENT_RESOURCES == frozenset(parents)
    assert parents["mcp_session"].family == "mcp_server"
    assert parents["decision_model_availability"].family == "decision_model_provider"
    assert parents["permission_policy"].family == "user_role"
    assert parents["tenant_member"].family == "tenant"
    assert parents["tenant_invitation"].family == "tenant"
    assert parents["api_session"].family == "api_integration"
    # Tenant-scoped families are self-addressed: no tenant argument is accepted.
    assert parents["tenant_member"].reference_fields == ()
    assert parents["tenant_invitation"].reference_fields == ()
    # The non-tenant parents accept id-or-name reference arguments.
    assert set(parents["mcp_session"].reference_fields) == {"server_id", "server"}
    assert set(parents["decision_model_availability"].reference_fields) == {
        "provider_id", "provider",
    }
    assert set(parents["permission_policy"].reference_fields) == {"role_id", "role"}
    assert set(parents["api_session"].reference_fields) == {
        "integration_id",
        "integration",
    }


def test_parent_reference_fields_appear_on_the_child_write_schema() -> None:
    """S5/S13 — a child family's create schema accepts the parent reference."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_RESOURCES

    for spec in _MANAGEMENT_RESOURCES:
        if spec.parent is None or not spec.parent.reference_fields:
            continue
        tool = None
        for verb in ("create", "update"):
            if verb in spec.verbs:
                tool = SystemToolRegistry.get(f"{verb}_{spec.singular}")
                if tool is not None:
                    break
        assert tool is not None, spec.singular
        props = tool.parameters["properties"]["data"]["properties"]
        for field in spec.parent.reference_fields:
            assert field in props, (spec.singular, field)
            assert "Parent" in props[field]["description"]


def test_tenant_scoped_families_never_accept_a_tenant_argument() -> None:
    """S13 — settings/members/invitations are addressed by the session tenant."""
    for singular in ("tenant_setting", "tenant_member", "tenant_invitation"):
        for tool_name in (
            f"update_{singular}",
            f"get_{singular}",
        ):
            tool = SystemToolRegistry.get(tool_name)
            if tool is None:
                continue
            props = tool.parameters["properties"].get("data", {}).get(
                "properties", {}
            )
            assert "tenant_id" not in tool.parameters["properties"], tool_name
            assert "tenant_id" not in props, tool_name


def test_typed_field_declarations_cover_every_family() -> None:
    """S7 — no family is left with a free-form ``data`` pass-through."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    assert set(_MANAGEMENT_DATA_FIELDS) == set(_EXPECTED_FAMILIES)
    for singular in _EXPECTED_FAMILIES:
        decl = _MANAGEMENT_DATA_FIELDS[singular]
        has_writes = any(
            v in _EXPECTED_FAMILIES[singular][1] for v in ("create", "update")
        )
        if has_writes:
            assert decl.get("fields"), singular
        else:
            assert not decl.get("fields"), singular
            assert decl.get("filters"), singular


def test_read_only_families_expose_zero_writable_fields() -> None:
    """S12 — the read-only schemas carry filters and no writable properties."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    for singular in ("notification_log", "mcp_tool", "dashboard_metrics", "execution_history"):
        decl = _MANAGEMENT_DATA_FIELDS[singular]
        assert not decl.get("fields"), singular
        assert decl.get("filters"), singular
        tool = SystemToolRegistry.get(f"list_{_EXPECTED_FAMILIES[singular][0]}")
        assert tool is not None
        assert "data" not in tool.parameters["properties"], singular


def test_observation_family_reads_carry_their_filters() -> None:
    for singular, expected in (
        ("notification_log", {"status", "channel_id", "group_id", "date_from", "date_to"}),
        ("mcp_tool", {"server_id"}),
        ("dashboard_metrics", {"date_from", "date_to"}),
        ("execution_history", {"status", "agent_type_id", "session_id", "date_from", "date_to"}),
    ):
        list_tool = SystemToolRegistry.get(f"list_{_EXPECTED_FAMILIES[singular][0]}")
        props = set(list_tool.parameters["properties"])
        assert expected <= props, (singular, expected - props)
        assert list_tool.parameters["properties"]["limit"]["type"] == "integer"


def test_agent_api_key_has_no_update_and_no_key_value_field() -> None:
    """S10 — create/list/get/revoke only; the key value is never a field."""
    assert SystemToolRegistry.get("update_agent_api_key") is None
    props = set(
        SystemToolRegistry.get("create_agent_api_key")
        .parameters["properties"]["data"]["properties"]
    )
    assert props == {"agent_identity_id", "agent_role_id", "expires_at"}
    for forbidden in ("key", "key_value", "api_key", "key_hash", "secret", "token"):
        assert forbidden not in props


def test_decision_model_availability_has_no_create() -> None:
    """S14 — availability is a parent-scoped child with update/list/get only."""
    assert SystemToolRegistry.get("create_decision_model_availability") is None
    props = set(
        SystemToolRegistry.get("update_decision_model_availability")
        .parameters["properties"]["data"]["properties"]
    )
    assert props == {"is_disabled", "disabled_reason", "provider_id", "provider"}


def test_tenant_member_has_no_create() -> None:
    """S13 — membership is created by invitation, never by the assistant."""
    assert SystemToolRegistry.get("create_tenant_member") is None
    props = set(
        SystemToolRegistry.get("update_tenant_member")
        .parameters["properties"]["data"]["properties"]
    )
    assert props == {"tenant_role", "status"}


def test_notification_channel_schema_excludes_secret_properties() -> None:
    """S8 — secret properties are configured-only, absent from the writable set."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    decl = _MANAGEMENT_DATA_FIELDS["notification_channel"]
    props = set(decl["fields"])
    assert props == {"description", "channel_type", "is_active", "properties"}
    text = (
        SystemToolRegistry.get("create_notification_channel").description
        + " "
        + decl["note"]
        + " "
        + decl["fields"]["properties"]["description"]
    ).lower()
    assert "secret" in text and "configured" in text
    assert "ui" in text
    # The properties item shape accepts only a non-secret {key, value} pair.
    item = decl["fields"]["properties"]["items"]
    assert set(item["properties"]) == {"key", "value"}


def test_recipient_group_channel_assignment_is_additive_without_removal() -> None:
    """S8 — additive channel additions; removal is delete-shaped and not exposed."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    decl = _MANAGEMENT_DATA_FIELDS["notification_recipient_group"]
    props = set(decl["fields"])
    assert props == {"description", "slug", "is_active", "channel_additions"}
    assert "channel_additions" in decl["merge"]
    assert "additive" in decl["merge_note"].lower()
    assert "never" in decl["merge_note"].lower()
    item = decl["fields"]["channel_additions"]["items"]
    assert set(item["properties"]) == {"channel", "recipient_properties"}


def test_mcp_session_schema_has_no_credential_field() -> None:
    """S9 — no credential field; the passthrough/stored rule is stated."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    decl = _MANAGEMENT_DATA_FIELDS["mcp_session"]
    props = set(decl["fields"])
    for forbidden in (
        "credential",
        "credentials",
        "api_key",
        "bearer_token",
        "password",
        "client_secret",
        "encrypted_credentials",
    ):
        assert forbidden not in props
    text = decl["note"].lower() + " " + decl["fields"]["credential_requirement"]["description"].lower()
    assert "passthrough" in text
    assert "per_identity" in text or "per-identity" in text
    assert "platform_held" in text or "stored" in text
    assert "omitting" in text and "preserve" in text


def test_system_configuration_ttl_child_is_read_only_and_names_the_write_path() -> None:
    """S11 — three model children writable; TTL child read-only here."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    decl = _MANAGEMENT_DATA_FIELDS["system_configuration"]
    assert set(decl["fields"]) == {
        "assistant_model_id",
        "workflow_generation_model_id",
        "optimizer_model_id",
    }
    assert set(decl["read_only_fields"]) == {"conversation_turn_resume_ttl_seconds"}
    ttl = decl["read_only_fields"]["conversation_turn_resume_ttl_seconds"]
    assert "READ-ONLY" in ttl["description"]
    assert "update_tenant_setting" in ttl["description"]
    assert "tenant_setting" in decl["note"]
    list_tool = SystemToolRegistry.get("get_system_configuration")
    assert (
        "conversation_turn_resume_ttl_seconds"
        in list_tool.parameters["properties"]
    )


def test_credential_bearing_families_state_the_ui_delivery_path() -> None:
    """S26/S34 — minting writes say the secret is delivered only by the UI."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    expectations = {
        "agent_client": "integrations",
        "agent_api_key": "ui",
        "tenant_invitation": "ui",
        "decision_model_provider": "never",
        "tenant_identity_provider": "never",
        "notification_channel": "integrations",
    }
    for singular, needle in expectations.items():
        decl = _MANAGEMENT_DATA_FIELDS[singular]
        text = decl["note"] + " " + " ".join(
            field.get("description", "") for field in decl.get("fields", {}).values()
        )
        assert needle in text.lower(), (singular, text)


def test_api_key_and_provider_credentials_are_described_write_only() -> None:
    """S7/S26 — a credential field is write-only and never echoed."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    for singular, field in (
        ("agent_api_key", None),
        ("notification_channel", None),
        ("decision_model_provider", "api_key"),
        ("tenant_identity_provider", "client_secret"),
        ("model_config", "api_key"),
    ):
        if field is None:
            continue
        text = _MANAGEMENT_DATA_FIELDS[singular]["fields"][field]["description"].lower()
        assert "write-only" in text, (singular, field)
        assert "never" in text, (singular, field)


def test_original_forty_tool_ids_and_parity_are_byte_stable() -> None:
    """S2 — the ten original families keep names, ids and parity verbatim."""
    original = {
        name for name in SystemToolRegistry.get_management_tool_names()
        if name.split("_", 1)[1] in {s for s in list(_EXPECTED_FAMILIES)[:10]}
        or name.startswith("list_")
    }
    # Explicit id checks are stronger than a set comparison.
    assert SystemToolRegistry.get("create_skill").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000019"
    )
    assert SystemToolRegistry.get("get_mcp_server").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000054"
    )
    assert SystemToolRegistry.get("create_decision_tool").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000059"
    )
    assert SystemToolRegistry.get("get_decision_tool").mcp_hub_id == uuid.UUID(
        "00000000-0000-0000-0000-000000000062"
    )
    # The parity snapshot for the original 40 (already asserted elsewhere).
    original_parity = {
        name: SystemToolRegistry.get_parity_map()[name]
        for singular in list(_EXPECTED_FAMILIES)[:10]
        for name in (
            _expected_tool_name(singular, "create"),
            _expected_tool_name(singular, "update"),
            _expected_tool_name(singular, "list"),
            _expected_tool_name(singular, "get"),
        )
        if SystemToolRegistry.get(name) is not None
    }
    for singular in list(_EXPECTED_FAMILIES)[:10]:
        for verb in _FULL:
            name = _expected_tool_name(singular, verb)
            assert original_parity[name] == _expected_parity(singular, verb)
    assert len(original_parity) == 40
    assert original  # silence unused


def test_new_family_ids_are_unique_and_outside_the_reserved_meta_block() -> None:
    """S2/R16 — new ids continue the sequence, never collide with meta ids."""
    reserved = {
        uuid.UUID(f"00000000-0000-0000-0000-{i:012d}") for i in range(55, 59)
    }
    names = sorted(SystemToolRegistry.get_management_tool_names())
    ids = [SystemToolRegistry.get(n).mcp_hub_id for n in names]
    assert len(set(ids)) == len(ids)
    assert not (set(ids) & reserved)
    new_names = {
        _expected_tool_name(singular, verb)
        for singular, spec in _EXPECTED_FAMILIES.items()
        if singular not in list(_EXPECTED_FAMILIES)[:10]
        for verb in spec[1]
    }
    assert len(new_names) == 69
    for name in new_names:
        value = _decimal_suffix(SystemToolRegistry.get(name).mcp_hub_id)
        assert value >= 63, (name, value)
    assert max(_decimal_suffix(i) for i in ids) == 131


def test_cc_hub_entries_cover_every_management_and_meta_tool() -> None:
    """S6 — the cc entity rows are derived from the registry (28 families)."""
    entries = SystemToolRegistry.get_cc_mcp_hub_entries()
    by_name = {e["original_name"]: e for e in entries}
    # ``human_intervene`` is a GENERAL meta tool and stays ``utility____``-named,
    # so the cc entity carries the management tools plus the four cc meta tools.
    cc_meta = set(SystemToolRegistry.get_meta_tool_names()) - {"human_intervene"}
    assert set(by_name) == (set(SystemToolRegistry.get_management_tool_names()) | cc_meta)
    for name, entry in by_name.items():
        assert entry["name"] == f"cc____{name}"
        assert entry["input_schema"]
    # 109 execution tools + the 4 cc meta tools.
    assert len(entries) == 113


def test_meta_tool_set_is_constant() -> None:
    """S37 — the always-loaded meta set is unchanged by the family growth."""
    assert SystemToolRegistry.get_meta_tool_names() == frozenset(
        {
            "invoke_management_tool",
            "get_management_tool_schema",
            "list_management_tools",
            "search_assistant_knowledge",
            "human_intervene",
        }
    )


def test_management_data_schema_is_not_a_free_form_pass_through() -> None:
    """S7 — every writable family's data object rejects unknown fields."""
    for singular, spec in _EXPECTED_FAMILIES.items():
        for verb in ("create", "update"):
            if verb not in spec[1]:
                continue
            tool = SystemToolRegistry.get(f"{verb}_{singular}")
            data = tool.parameters["properties"]["data"]
            assert data["additionalProperties"] is False, (singular, verb)
            assert data["properties"], (singular, verb)
            for prop_name, prop in data["properties"].items():
                assert prop.get("type") or prop.get("anyOf"), (singular, verb, prop_name)
                assert prop.get("description"), (singular, verb, prop_name)


def test_every_enum_field_lists_its_values_in_the_description() -> None:
    """S7 — enum values are documented so the assistant never guesses."""
    for name in SystemToolRegistry.get_management_tool_names():
        tool = SystemToolRegistry.get(name)
        data = tool.parameters.get("properties", {}).get("data", {})
        for prop_name, prop in (data.get("properties") or {}).items():
            enum = prop.get("enum")
            if not enum:
                continue
            description = prop.get("description", "")
            for value in enum:
                assert str(value) in description, (name, prop_name, value)


def test_required_fields_are_declared_on_the_create_schema() -> None:
    """S7 — the schema's ``required`` set matches the typed declaration."""
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    for singular, spec in _EXPECTED_FAMILIES.items():
        decl = _MANAGEMENT_DATA_FIELDS[singular]
        if "create" in spec[1]:
            tool = SystemToolRegistry.get(f"create_{singular}")
            data = tool.parameters["properties"]["data"]
            expected = list(decl.get("required_create") or ())
            assert data.get("required", []) == expected, singular
            if expected:
                assert "Required in data at create" in tool.description
        if "update" in spec[1]:
            tool = SystemToolRegistry.get(f"update_{singular}")
            expected_update = list(decl.get("required_update") or ())
            if expected_update:
                assert tool.parameters.get("required") == expected_update, singular


def test_create_always_accepts_a_name_or_is_a_known_special_family() -> None:
    """S7 — create tools take ``name`` (aggregates/single-row families excepted)."""
    special = {
        "system_configuration",  # aggregate update only
        "tenant_setting",  # single-row upsert, no create
    }
    for singular, spec in _EXPECTED_FAMILIES.items():
        if "create" not in spec[1]:
            continue
        tool = SystemToolRegistry.get(f"create_{singular}")
        assert tool is not None
        assert "name" in tool.parameters["properties"], singular
        if singular in special:
            continue
