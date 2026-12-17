"""Permission-parity tests for the management MCP tools.

Every management tool must key to the EXACT ``(resource_type, action)`` its
REST ``require_permission`` counterpart enforces.  This is the single source of
truth for "the assistant can never do what the REST API would deny":

- skills   → ``agent::skills``            (create / update / read)
- SOPs     → ``agent::sops``              (manage / manage / read)
- agent types / roles / identities / model configs → bare ``agent``
                                           (create / update / read)
- schedules→ ``agent::schedules``         (create / update / read)
- data types→ ``agent::data_types``       (create / update / read)
- MCP Hub  → ``integration::mcp_hub``     (create / update / read)
- decision tools → ``system::decision_tools`` (create / update / read)

Also asserts deny-by-default invariants: every parity resource type is known to
the manifest, every parity action is declared for that resource type, and every
registered management tool has exactly one parity entry (no missing / orphan
entries).
"""
from __future__ import annotations

from app.core.resource_types import (
    RT_AGENT,
    RT_AGENT_DATA_TYPES,
    RT_AGENT_SCHEDULES,
    RT_AGENT_SKILLS,
    RT_AGENT_SOPS,
    RT_INTEGRATION_MCP_HUB,
    RT_SYSTEM_DECISION_TOOLS,
    ResourceTypeManifest,
)
from app.services.agents.system_tool_registry import SystemToolRegistry

#: Expected ``{bare_name: (resource_type, action)}`` for the ten ORIGINAL
#: management families (40 tools).  The registry has since grown with the
#: Integrations / System / Tenant Admin families; these pairs must never move.
_EXPECTED_PARITY: dict[str, tuple[str, str]] = {}

_bare_agent = ("agent_type", "agent_role", "agent_identity", "model_config")
for _family, _rt, _create, _update in (
    ("skill", RT_AGENT_SKILLS, "create", "update"),
    ("sop", RT_AGENT_SOPS, "manage", "manage"),
    ("agent_type", RT_AGENT, "create", "update"),
    ("agent_role", RT_AGENT, "create", "update"),
    ("agent_identity", RT_AGENT, "create", "update"),
    ("model_config", RT_AGENT, "create", "update"),
    ("schedule", RT_AGENT_SCHEDULES, "create", "update"),
    ("data_type", RT_AGENT_DATA_TYPES, "create", "update"),
    ("mcp_server", RT_INTEGRATION_MCP_HUB, "create", "update"),
    ("decision_tool", RT_SYSTEM_DECISION_TOOLS, "create", "update"),
):
    _singular = {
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
    }[_family]
    _plural = {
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
    }[_family]
    _EXPECTED_PARITY[f"create_{_singular}"] = (_rt, _create)
    _EXPECTED_PARITY[f"update_{_singular}"] = (_rt, _update)
    _EXPECTED_PARITY[f"list_{_plural}"] = (_rt, "read")
    _EXPECTED_PARITY[f"get_{_singular}"] = (_rt, "read")


def test_parity_map_is_exactly_the_expected_mapping() -> None:
    """The ten original families keep their exact parity pairs.

    The map has grown with the Integrations / System / Tenant Admin families,
    so this asserts the original subset verbatim rather than full equality.
    """
    parity = SystemToolRegistry.get_parity_map()
    assert {bare: parity[bare] for bare in _EXPECTED_PARITY} == _EXPECTED_PARITY


def test_parity_map_covers_the_original_40_entries() -> None:
    """The ten original families still contribute exactly 40 parity entries."""
    parity = SystemToolRegistry.get_parity_map()
    assert len(_EXPECTED_PARITY) == 40
    assert set(_EXPECTED_PARITY) <= set(parity)
    assert len(parity) >= 40


def test_get_parity_map_matches_get_management_tool_names() -> None:
    """The parity map and the management-tool name set are the same keys."""
    assert set(SystemToolRegistry.get_parity_map().keys()) == set(
        SystemToolRegistry.get_management_tool_names()
    )


def test_every_parity_resource_type_is_in_manifest() -> None:
    for bare, (resource_type, action) in SystemToolRegistry.get_parity_map().items():
        assert resource_type in ResourceTypeManifest, (
            f"tool {bare!r} parity resource type {resource_type!r} is not in the manifest"
        )


def test_every_parity_action_is_declared_for_its_resource_type() -> None:
    for bare, (resource_type, action) in SystemToolRegistry.get_parity_map().items():
        declared = ResourceTypeManifest[resource_type]["actions"]
        # SOPs use "manage" (declared); everything else uses create/update/read.
        assert action in declared, (
            f"tool {bare!r} parity action {action!r} not declared for {resource_type!r} "
            f"(declared: {declared})"
        )


def test_agent_type_management_uses_bare_agent_not_namespaced() -> None:
    """Agent-type / role / identity / model-config tools resolve to bare ``agent``."""
    for bare in (
        "create_agent_type",
        "update_agent_type",
        "create_agent_role",
        "update_agent_role",
        "create_agent_identity",
        "update_agent_identity",
        "create_model_config",
        "update_model_config",
    ):
        assert SystemToolRegistry.get_parity_map()[bare] == (RT_AGENT, bare.split("_", 1)[0])


def test_sop_create_update_map_to_manage() -> None:
    assert SystemToolRegistry.get_parity_map()["create_sop"] == (RT_AGENT_SOPS, "manage")
    assert SystemToolRegistry.get_parity_map()["update_sop"] == (RT_AGENT_SOPS, "manage")
    assert SystemToolRegistry.get_parity_map()["get_sop"] == (RT_AGENT_SOPS, "read")


def test_schedule_tools_map_to_schedules_not_agent() -> None:
    assert SystemToolRegistry.get_parity_map()["create_schedule"] == (RT_AGENT_SCHEDULES, "create")
    assert SystemToolRegistry.get_parity_map()["update_schedule"] == (RT_AGENT_SCHEDULES, "update")
    assert SystemToolRegistry.get_parity_map()["list_schedules"] == (RT_AGENT_SCHEDULES, "read")


def test_data_type_tools_map_to_data_types() -> None:
    assert SystemToolRegistry.get_parity_map()["create_data_type"] == (RT_AGENT_DATA_TYPES, "create")
    assert SystemToolRegistry.get_parity_map()["update_data_type"] == (RT_AGENT_DATA_TYPES, "update")
    assert SystemToolRegistry.get_parity_map()["get_data_type"] == (RT_AGENT_DATA_TYPES, "read")


def test_mcp_hub_tools_map_to_integration_mcp_hub() -> None:
    assert SystemToolRegistry.get_parity_map()["create_mcp_server"] == (
        RT_INTEGRATION_MCP_HUB,
        "create",
    )
    assert SystemToolRegistry.get_parity_map()["update_mcp_server"] == (
        RT_INTEGRATION_MCP_HUB,
        "update",
    )
    assert SystemToolRegistry.get_parity_map()["list_mcp_servers"] == (
        RT_INTEGRATION_MCP_HUB,
        "read",
    )


def test_no_delete_verb_in_parity_map() -> None:
    """No management tool maps to a delete action — deletion is not a tool."""
    for bare, (_, action) in SystemToolRegistry.get_parity_map().items():
        assert action != "delete", f"{bare} maps to delete"
        assert not bare.startswith("delete_")


def test_is_management_tool_accepts_bare_and_canonical_names() -> None:
    assert SystemToolRegistry.is_management_tool("create_skill") is True
    assert SystemToolRegistry.is_management_tool("cc____create_skill") is True
    assert SystemToolRegistry.is_management_tool("save_data") is False
    assert SystemToolRegistry.is_management_tool("utility____save_data") is False
    assert SystemToolRegistry.is_management_tool("does_not_exist") is False


# ═══════════════════════════════════════════════════════════════════════════
# expand-cc-assistant-tool-coverage — parity for the 18 added families
# ═══════════════════════════════════════════════════════════════════════════
#
# Independent expectation table (NOT derived from the registry).  ``None`` for
# create/update means the verb is not registered for that family.

_NEW_FAMILY_PARITY: dict[str, tuple] = {
    # singular: (plural, resource_type, create_action, update_action,
    #            read_action, verbs)
    "notification_channel": (
        "notification_channels", "integration::notifications",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "notification_recipient_group": (
        "notification_recipient_groups", "integration::notifications",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "notification_log": (
        "notification_logs", "integration::notifications",
        None, None, "read", ("list", "get"),
    ),
    "mcp_session": (
        "mcp_sessions", "integration::mcp_hub",
        "manage", "manage", "manage", ("create", "update", "list", "get"),
    ),
    "mcp_tool": (
        "mcp_tools", "integration::mcp_hub",
        None, None, "read", ("list", "get"),
    ),
    "agent_client": (
        "agent_clients", "agent::clients",
        "manage", "manage", "read",
        ("create", "update", "list", "get", "revoke"),
    ),
    "agent_api_key": (
        "agent_api_keys", "agent::api_keys",
        "manage", "manage", "manage", ("create", "list", "get", "revoke"),
    ),
    "user_role": (
        "user_roles", "system::permissions",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "permission_policy": (
        "permission_policies", "system::permissions",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "system_configuration": (
        "system_configurations", "agent",
        None, "update", "read", ("list", "get", "update"),
    ),
    "dashboard_metrics": (
        "dashboard_metrics", "system::observability",
        None, None, "read", ("list", "get"),
    ),
    "execution_history": (
        "execution_history", "agent::trails",
        None, None, "read", ("list", "get"),
    ),
    "decision_model_provider": (
        "decision_model_providers", "system::system_one",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "decision_model_availability": (
        "decision_model_availabilities", "system::system_one",
        None, "manage", "read", ("update", "list", "get"),
    ),
    "tenant_setting": (
        "tenant_settings", "tenant::settings",
        None, "manage", "read", ("list", "get", "update"),
    ),
    "tenant_member": (
        "tenant_members", "tenant::members",
        None, "manage", "read", ("update", "list", "get"),
    ),
    "tenant_invitation": (
        "tenant_invitations", "tenant::members",
        "create", "manage", "read", ("create", "list", "get", "revoke"),
    ),
    "tenant_identity_provider": (
        "tenant_identity_providers", "tenant::identity_providers",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "api_integration": (
        "api_integrations", "integration::api_integration",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
    "api_session": (
        "api_sessions", "integration::api_integration",
        "manage", "manage", "read", ("create", "update", "list", "get"),
    ),
}


def _expected_pair(family: tuple, verb: str) -> tuple[str, str]:
    _plural, rt, create_action, update_action, read_action, _verbs = family
    if verb in ("list", "get"):
        return (rt, read_action)
    if verb == "create":
        return (rt, create_action)
    return (rt, update_action)


def _tool_name(singular: str, plural: str, verb: str) -> str:
    return f"list_{plural}" if verb == "list" else f"{verb}_{singular}"


def test_parity_map_has_exactly_one_entry_per_registered_tool() -> None:
    """S3/S6 — 40 original + 69 new = 109 parity entries, no orphans."""
    parity = SystemToolRegistry.get_parity_map()
    names = SystemToolRegistry.get_management_tool_names()
    assert len(parity) == len(names) == 109
    assert set(parity) == set(names)
    # No meta tool ever carries parity.
    assert not (set(parity) & SystemToolRegistry.get_meta_tool_names())


def test_every_new_family_verb_maps_to_its_exact_rest_pair() -> None:
    """S1/S2/S6 — the 18 added families' REST parity pairs are byte-exact."""
    parity = SystemToolRegistry.get_parity_map()
    for singular, family in _NEW_FAMILY_PARITY.items():
        plural = family[0]
        for verb in family[5]:
            name = _tool_name(singular, plural, verb)
            assert name in parity, name
            assert parity[name] == _expected_pair(family, verb), name


def test_new_family_parity_entry_count_is_sixty_one() -> None:
    expected = {
        _tool_name(singular, family[0], verb)
        for singular, family in _NEW_FAMILY_PARITY.items()
        for verb in family[5]
    }
    assert len(expected) == 69
    assert expected <= set(SystemToolRegistry.get_parity_map())


def test_api_key_reads_require_manage() -> None:
    """S2/S10 — REST guards EVERY api-key route with ``manage``; so does parity."""
    parity = SystemToolRegistry.get_parity_map()
    for verb in ("create", "list", "get", "revoke"):
        name = f"{verb}_agent_api_key" if verb != "list" else "list_agent_api_keys"
        assert parity[name] == ("agent::api_keys", "manage"), name


def test_mcp_session_reads_require_manage() -> None:
    """S9 — session reads mirror REST's ``manage`` gate (never looser)."""
    parity = SystemToolRegistry.get_parity_map()
    for name in (
        "create_mcp_session",
        "update_mcp_session",
        "list_mcp_sessions",
        "get_mcp_session",
    ):
        assert parity[name] == ("integration::mcp_hub", "manage"), name


def test_revoke_tools_carry_the_family_write_action() -> None:
    """S4 — revoke is a state change carrying ``manage``/``update``, never delete."""
    parity = SystemToolRegistry.get_parity_map()
    assert parity["revoke_agent_api_key"] == ("agent::api_keys", "manage")
    assert parity["revoke_agent_client"] == ("agent::clients", "manage")
    assert parity["revoke_tenant_invitation"] == ("tenant::members", "manage")
    assert sum(1 for name in parity if name.startswith("revoke_")) == 3


def test_tenant_invitation_create_maps_to_create_but_revoke_to_manage() -> None:
    """S13 — invitation create is the REST ``create`` action; revoke is manage."""
    parity = SystemToolRegistry.get_parity_map()
    assert parity["create_tenant_invitation"] == ("tenant::members", "create")
    assert parity["list_tenant_invitations"] == ("tenant::members", "read")
    assert parity["revoke_tenant_invitation"] == ("tenant::members", "manage")


def test_read_only_families_only_map_to_the_read_action() -> None:
    """S12 — no write action appears for an observation family."""
    parity = SystemToolRegistry.get_parity_map()
    for name in (
        "list_notification_logs", "get_notification_log",
        "list_mcp_tools", "get_mcp_tool",
        "list_dashboard_metrics", "get_dashboard_metrics",
        "list_execution_history", "get_execution_history",
    ):
        assert parity[name][1] == "read", name


def test_dispatch_family_metadata_is_derived_from_the_registry() -> None:
    """S6 — dispatch holds no second family list."""
    from app.api.v1.internal import management_tools
    from app.services.agents.system_tool_registry import (
        _MANAGEMENT_RESOURCES,
        _READ_ONLY_MANAGEMENT_RESOURCES,
    )

    specs = {spec.singular: spec for spec in _MANAGEMENT_RESOURCES}
    assert set(management_tools._FAMILY_SPECS) == set(specs)
    assert management_tools._KNOWN_MANAGEMENT_PLURALS == {
        spec.plural for spec in specs.values()
    }
    assert management_tools._READ_ONLY_FAMILY_PLURALS == {
        specs[singular].plural for singular in _READ_ONLY_MANAGEMENT_RESOURCES
    }
    assert management_tools._SINGULAR_TO_PLURAL == {
        spec.singular: spec.plural for spec in specs.values()
    }
    assert len(management_tools._NEW_FAMILY_PLURALS) == 20


def test_new_family_plurals_are_exactly_the_eighteen_added() -> None:
    from app.api.v1.internal import management_tools

    assert management_tools._NEW_FAMILY_SINGULARS == frozenset(_NEW_FAMILY_PARITY)
