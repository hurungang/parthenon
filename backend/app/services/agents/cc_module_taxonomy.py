"""Module taxonomy for the Control Center Assistant's management skills.

Maps every management *execution* tool (``SystemToolRegistry`` management
category, minus the constant meta tools) into exactly one ``cc-<module>``
skill.  The assistant seeder uses this as the single source of truth: it
asserts the mapping covers every execution tool exactly once so the split can
never drift from the registry.

Each module skill binds only its module's tools.  ``load_skill("<module>")``
then materialises a handful of schemas instead of the old 114-tool dump.
"""
from __future__ import annotations

#: ``{module_skill_name: (bare_tool_name, ...)}`` — one entry per tool.
CC_MODULE_TOOLS: dict[str, tuple[str, ...]] = {
    "cc-agent-identity": (
        "create_agent_identity",
        "get_agent_identity",
        "list_agent_identities",
        "update_agent_identity",
    ),
    "cc-agent-role": (
        "create_agent_role",
        "get_agent_role",
        "list_agent_roles",
        "update_agent_role",
    ),
    "cc-agent-type": (
        "create_agent_type",
        "get_agent_type",
        "list_agent_types",
        "update_agent_type",
    ),
    "cc-skill": (
        "create_skill",
        "get_skill",
        "list_skills",
        "update_skill",
    ),
    "cc-sop": (
        "create_sop",
        "get_sop",
        "list_sops",
        "update_sop",
    ),
    "cc-model-config": (
        "create_model_config",
        "get_model_config",
        "list_model_configs",
        "update_model_config",
    ),
    "cc-mcp-server": (
        "create_mcp_server",
        "get_mcp_server",
        "list_mcp_servers",
        "update_mcp_server",
    ),
    "cc-mcp-session": (
        "create_mcp_session",
        "get_mcp_session",
        "list_mcp_sessions",
        "update_mcp_session",
    ),
    "cc-mcp-tool-discovery": (
        "get_mcp_tool",
        "list_mcp_tools",
    ),
    "cc-schedule": (
        "create_schedule",
        "get_schedule",
        "list_schedules",
        "update_schedule",
    ),
    "cc-data-type": (
        "create_data_type",
        "get_data_type",
        "list_data_types",
        "update_data_type",
    ),
    "cc-decision-tool": (
        "create_decision_tool",
        "get_decision_tool",
        "list_decision_tools",
        "update_decision_tool",
    ),
    "cc-decision-model-provider": (
        "create_decision_model_provider",
        "get_decision_model_provider",
        "list_decision_model_providers",
        "update_decision_model_provider",
        "get_decision_model_availability",
        "list_decision_model_availabilities",
        "update_decision_model_availability",
    ),
    "cc-notification": (
        "create_notification_channel",
        "get_notification_channel",
        "list_notification_channels",
        "update_notification_channel",
        "create_notification_recipient_group",
        "get_notification_recipient_group",
        "list_notification_recipient_groups",
        "update_notification_recipient_group",
        "get_notification_log",
        "list_notification_logs",
    ),
    "cc-agent-client": (
        "create_agent_client",
        "get_agent_client",
        "list_agent_clients",
        "update_agent_client",
        "revoke_agent_client",
    ),
    "cc-agent-api-key": (
        "create_agent_api_key",
        "get_agent_api_key",
        "list_agent_api_keys",
        "revoke_agent_api_key",
    ),
    "cc-api-integration": (
        "create_api_integration",
        "get_api_integration",
        "list_api_integrations",
        "update_api_integration",
        "create_api_session",
        "get_api_session",
        "list_api_sessions",
        "update_api_session",
    ),
    "cc-permission": (
        "create_permission_policy",
        "get_permission_policy",
        "list_permission_policies",
        "update_permission_policy",
        "create_user_role",
        "get_user_role",
        "list_user_roles",
        "update_user_role",
    ),
    "cc-system-config": (
        "get_system_configuration",
        "list_system_configurations",
        "update_system_configuration",
    ),
    "cc-observation": (
        "get_dashboard_metrics",
        "list_dashboard_metrics",
        "get_execution_history",
        "list_execution_history",
    ),
    "cc-tenant": (
        "get_tenant_setting",
        "list_tenant_settings",
        "update_tenant_setting",
        "get_tenant_member",
        "list_tenant_members",
        "update_tenant_member",
        "create_tenant_invitation",
        "get_tenant_invitation",
        "list_tenant_invitations",
        "revoke_tenant_invitation",
        "create_tenant_identity_provider",
        "get_tenant_identity_provider",
        "list_tenant_identity_providers",
        "update_tenant_identity_provider",
    ),
}


def all_module_tool_names() -> frozenset[str]:
    """Union of every bare tool name across all module skills."""
    return frozenset(tool for tools in CC_MODULE_TOOLS.values() for tool in tools)
