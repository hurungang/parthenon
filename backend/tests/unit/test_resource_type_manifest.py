"""
Tests for the Resource Type Manifest.

Validates that the manifest structure is correct and contains expected resource types.
"""
import pytest
from app.core.resource_types import (
    ResourceTypeManifest,
    MODULE_GROUPS,
    RT_AGENT_MANAGEMENT,
    RT_AGENT_ROLES,
    RT_AGENT_IDENTITIES,
    RT_AGENT_RUNTIME_CONTROL,
    RT_AGENT_SKILLS,
    RT_AGENT_SOPS,
    RT_AGENT_MODEL_CONFIGS,
    RT_AGENT_SCHEDULES,
    RT_AGENT_TRAILS,
    RT_AGENT_HUMAN_INTERVENTION,
    RT_AGENT_DATA_TYPES,
    RT_AGENT_OUTPUTS,
    RT_INTEGRATION_MCP_HUB,
    RT_INTEGRATION_NOTIFICATIONS,
    RT_SYSTEM_OBSERVABILITY,
    RT_SYSTEM_PERMISSIONS,
    RT_SYSTEM_CONFIG,
    get_module_from_resource_type,
    is_valid_wildcard,
)


def test_manifest_structure():
    """Manifest should be a dict mapping resource types to action dicts."""
    assert isinstance(ResourceTypeManifest, dict)
    assert len(ResourceTypeManifest) > 0

    for resource_type, config in ResourceTypeManifest.items():
        assert isinstance(resource_type, str)
        assert isinstance(config, dict)
        assert "actions" in config
        actions = config["actions"]
        assert isinstance(actions, list)
        assert len(actions) > 0
        for action in actions:
            assert isinstance(action, str)
            assert len(action) > 0


def test_manifest_has_31_entries():
    """Manifest should contain exactly 33 resource types
    (32 namespaced + bare 'agent'). FIX-20261101-014511 added
    integration::control_center; expand-cc-assistant-tool-coverage added
    agent::clients and tenant::identity_providers; api-to-mcp-integration
    added integration::api_integration; cc-assistant-sop-role-permission
    added integration::system_mcp."""
    assert len(ResourceTypeManifest) == 33


def test_all_resource_type_constants_exist():
    """All exported RT_* constants should be keys in the manifest."""
    expected_types = [
        RT_AGENT_ROLES,
        RT_AGENT_IDENTITIES,
        RT_AGENT_MANAGEMENT,
        RT_AGENT_RUNTIME_CONTROL,
        RT_AGENT_SKILLS,
        RT_AGENT_SOPS,
        RT_AGENT_MODEL_CONFIGS,
        RT_AGENT_SCHEDULES,
        RT_AGENT_TRAILS,
        RT_AGENT_HUMAN_INTERVENTION,
        RT_AGENT_DATA_TYPES,
        RT_AGENT_OUTPUTS,
        RT_INTEGRATION_MCP_HUB,
        RT_INTEGRATION_NOTIFICATIONS,
        RT_SYSTEM_OBSERVABILITY,
        RT_SYSTEM_PERMISSIONS,
        RT_SYSTEM_CONFIG,
    ]

    for resource_type in expected_types:
        assert resource_type in ResourceTypeManifest, f"{resource_type} missing from manifest"


def test_permissions_resource_type_has_expected_actions():
    """system::permissions should have create, read, update, delete, manage, approve, reject."""
    actions = ResourceTypeManifest[RT_SYSTEM_PERMISSIONS]["actions"]
    assert "read" in actions
    assert "manage" in actions
    assert "create" in actions
    assert "approve" in actions
    assert "reject" in actions


def test_agent_management_resource_type_has_expected_actions():
    """agent::management should have CRUD + execute actions."""
    actions = ResourceTypeManifest[RT_AGENT_MANAGEMENT]["actions"]
    assert "create" in actions
    assert "read" in actions
    assert "update" in actions
    assert "delete" in actions
    assert "execute" in actions


def test_invalid_resource_type_not_in_manifest():
    """Invalid resource types should not be in manifest."""
    assert "role" not in ResourceTypeManifest
    assert "invalid_resource_type" not in ResourceTypeManifest
    assert "fake_module" not in ResourceTypeManifest
    assert "" not in ResourceTypeManifest


def test_module_groups_have_five_modules():
    """MODULE_GROUPS should contain agent, integration, system, platform, tenant."""
    assert set(MODULE_GROUPS.keys()) == {
        "agent",
        "integration",
        "system",
        "platform",
        "tenant",
    }


def test_agent_module_has_16_submodules():
    """Agent module should have 16 submodules (incl. agent::scripts and
    agent::clients)."""
    assert len(MODULE_GROUPS["agent"]) == 16


def test_integration_module_has_3_submodules():
    """Integration module should have 5 submodules (incl. api_integration,
    control_center and system_mcp)."""
    assert len(MODULE_GROUPS["integration"]) == 5


def test_system_module_has_5_submodules():
    """System module should have 5 submodules."""
    assert len(MODULE_GROUPS["system"]) == 5


def test_platform_module_has_3_submodules():
    """Platform module should have 3 submodules."""
    assert len(MODULE_GROUPS["platform"]) == 3
    for rt in MODULE_GROUPS["platform"]:
        assert rt.startswith("platform::")
        assert rt in ResourceTypeManifest


def test_tenant_module_has_3_submodules():
    """Tenant module should have 3 submodules (incl. tenant::identity_providers)."""
    assert len(MODULE_GROUPS["tenant"]) == 3
    for rt in MODULE_GROUPS["tenant"]:
        assert rt.startswith("tenant::")
        assert rt in ResourceTypeManifest


def test_tenant_management_resource_types_have_expected_actions():
    """platform::/tenant:: resource types should expose sensible action sets."""
    assert set(ResourceTypeManifest["platform::tenants"]["actions"]) == {
        "create",
        "read",
        "update",
        "delete",
        "manage",
    }
    assert set(ResourceTypeManifest["platform::settings"]["actions"]) == {
        "read",
        "manage",
    }
    assert ResourceTypeManifest["platform::audit"]["actions"] == ["read"]
    assert set(ResourceTypeManifest["tenant::settings"]["actions"]) == {
        "read",
        "manage",
    }
    assert set(ResourceTypeManifest["tenant::members"]["actions"]) == {
        "create",
        "read",
        "update",
        "delete",
        "manage",
    }


def test_get_module_from_resource_type():
    """get_module_from_resource_type should extract the module prefix."""
    assert get_module_from_resource_type("agent::management") == "agent"
    assert get_module_from_resource_type("integration::mcp_hub") == "integration"
    assert get_module_from_resource_type("system::permissions") == "system"
    assert get_module_from_resource_type("not_a_namespaced_type") is None
    assert get_module_from_resource_type("") is None


def test_is_valid_wildcard():
    """is_valid_wildcard should accept valid wildcard patterns."""
    assert is_valid_wildcard("*::*") is True
    assert is_valid_wildcard("agent::*") is True
    assert is_valid_wildcard("integration::*") is True
    assert is_valid_wildcard("system::*") is True
    assert is_valid_wildcard("platform::*") is True
    assert is_valid_wildcard("tenant::*") is True
    assert is_valid_wildcard("invalid::*") is False
    assert is_valid_wildcard("*") is False
    assert is_valid_wildcard("agent::management") is False
    assert is_valid_wildcard("agent::") is False
    assert is_valid_wildcard("::*") is False


def test_trails_merges_conversation_and_result():
    """agent::trails should have the union of conversation and result actions."""
    actions = ResourceTypeManifest[RT_AGENT_TRAILS]["actions"]
    assert "create" in actions
    assert "read" in actions
    assert "update" in actions
    assert "delete" in actions


# ═══════════════════════════════════════════════════════════════════════════
# expand-cc-assistant-tool-coverage — the two adopted submodules (S28)
# ═══════════════════════════════════════════════════════════════════════════

#: Frozen action set per resource type at the time of this change.  A change
#: here (other than a DELIBERATE reviewed one) is a permission regression.
_MANIFEST_SNAPSHOT = {
    "agent::api_keys": ["read", "manage"],
    "agent": ["create", "read", "update", "delete", "execute"],
    "agent::roles": ["read", "manage"],
    "agent::identities": ["read", "manage"],
    "agent::management": ["create", "read", "update", "delete", "execute"],
    "agent::runtime_control": ["read", "execute"],
    "agent::skills": ["create", "read", "update", "delete", "execute"],
    "agent::sops": ["read", "manage"],
    "agent::model_configs": ["read", "manage"],
    "agent::schedules": ["create", "read", "update", "delete"],
    "agent::trails": ["create", "read", "update", "delete"],
    "agent::human_intervention": ["view", "respond"],
    "agent::data_types": ["create", "read", "update", "delete", "manage"],
    "agent::data": ["read"],
    "agent::outputs": ["read"],
    "agent::scripts": ["read", "manage"],
    "agent::clients": ["read", "manage"],
    "integration::mcp_hub": ["create", "read", "update", "delete", "execute", "manage"],
    "integration::notifications": ["read", "manage"],
    "integration::api_integration": ["read", "manage"],
    "integration::control_center": ["read", "manage", "execute"],
    "integration::system_mcp": ["read", "execute"],
    "system::observability": ["read"],
    "system::permissions": [
        "create", "read", "update", "delete", "manage", "approve", "reject",
    ],
    "system::system_config": ["read", "manage"],
    "system::system_one": ["read", "manage"],
    "system::decision_tools": ["create", "read", "update", "delete", "manage"],
    "platform::tenants": ["create", "read", "update", "delete", "manage"],
    "platform::settings": ["read", "manage"],
    "platform::audit": ["read"],
    "tenant::settings": ["read", "manage"],
    "tenant::members": ["create", "read", "update", "delete", "manage"],
    "tenant::identity_providers": ["read", "manage"],
}


def test_manifest_action_sets_are_unchanged_for_existing_types():
    """No existing resource type gained or lost an action in this change."""
    assert set(ResourceTypeManifest) == set(_MANIFEST_SNAPSHOT)
    for resource_type, actions in _MANIFEST_SNAPSHOT.items():
        assert ResourceTypeManifest[resource_type]["actions"] == actions, resource_type


def test_agent_clients_submodule_declared():
    from app.core.resource_types import RT_AGENT_CLIENTS

    assert RT_AGENT_CLIENTS == "agent::clients"
    assert ResourceTypeManifest[RT_AGENT_CLIENTS]["actions"] == ["read", "manage"]
    assert RT_AGENT_CLIENTS in MODULE_GROUPS["agent"]


def test_tenant_identity_providers_submodule_declared():
    from app.core.resource_types import RT_TENANT_IDENTITY_PROVIDERS

    assert RT_TENANT_IDENTITY_PROVIDERS == "tenant::identity_providers"
    assert ResourceTypeManifest[RT_TENANT_IDENTITY_PROVIDERS]["actions"] == [
        "read",
        "manage",
    ]
    assert RT_TENANT_IDENTITY_PROVIDERS in MODULE_GROUPS["tenant"]


def test_api_integration_submodule_declared():
    from app.core.resource_types import RT_INTEGRATION_API_INTEGRATION

    assert RT_INTEGRATION_API_INTEGRATION == "integration::api_integration"
    assert ResourceTypeManifest[RT_INTEGRATION_API_INTEGRATION]["actions"] == [
        "read",
        "manage",
    ]
    assert RT_INTEGRATION_API_INTEGRATION in MODULE_GROUPS["integration"]


def test_every_submodule_appears_in_exactly_one_module_group():
    seen: dict[str, str] = {}
    for group, resource_types in MODULE_GROUPS.items():
        for resource_type in resource_types:
            assert resource_type not in seen, (
                resource_type,
                seen.get(resource_type),
                group,
            )
            seen[resource_type] = group
    # Every namespaced type is grouped; bare ``agent`` is the only exception.
    for resource_type in ResourceTypeManifest:
        if resource_type == "agent":
            continue
        assert resource_type in seen, resource_type
