"""API v1 root router — aggregates all domain routers."""
from fastapi import APIRouter

from app.api.v1.api_keys import AdminApiKeyRouter
from app.api.v1.agent_clients import AdminAgentClientRouter
from app.api.v1.agents import (
    AgentIdentityRouter,
    AgentInstanceRouter,
    AgentJobRouter,
    AgentOAuthRouter,
    AgentRoleRouter,
    AgentTypeRouter,
    ModelAvailabilityRouter,
    ModelConfigRouter,
    ModelUsageGuardrailRouter,
    RuntimeControlRouter,
)
from app.api.v1.certificates import CertificatesRouter
from app.api.v1.conversations import ConversationRouter
from app.api.v1.dashboard import DashboardRouter
from app.api.v1.identity import IdentityRouter, PermissionRouter, RoleRouter
from app.api.v1.internal.agent_data import InternalAgentDataRouter
from app.api.v1.internal.authorization import InternalAuthorizationRouter
from app.api.v1.internal.validate_api_key import InternalAuthRouter
from app.api.v1.internal.agent_client_validation import InternalAgentClientRouter
from app.api.v1.internal.agent_client_invoke import InternalAgentClientInvokeRouter
from app.api.v1.internal.bootstrap import InternalBootstrapRouter
from app.api.v1.internal.certificates import InternalCertificatesRouter
from app.api.v1.internal.llm_mocking import InternalLLMMockRouter
from app.api.v1.internal.mcp_proxy import InternalMcpProxyRouter
from app.api.v1.internal.platform_token import InternalPlatformTokenRouter
from app.api.v1.internal.skills_dispatch import SkillsDispatchRouter
from app.api.v1.internal.outputs import InternalOutputsRouter
from app.api.v1.internal.scripts import InternalScriptsRouter
from app.api.v1.internal.session_data import InternalSessionDataRouter
from app.api.v1.internal.system_tools import router as InternalSystemToolsRouter
from app.api.v1.internal.optimization_tools import router as InternalOptimizationToolsRouter
from app.api.v1.internal.management_tools import (
    resolve_router as InternalManagementToolsResolveRouter,
    meta_router as InternalManagementToolsMetaRouter,
    router as InternalManagementToolsRouter,
)
from app.api.v1.internal.token_health import InternalTokenHealthRouter
from app.api.v1.intervene import InterveneRouter
from app.api.v1.mcp_hub import McpOAuthRouter, McpServerRouter, McpSessionRouter, McpToolRouter
from app.api.v1.api_integrations import (
    ApiIntegrationRouter,
    ApiIntegrationSessionRouter,
    ApiIntegrationVersionRouter,
)
from app.api.v1.notifications import NotificationRouter
from app.api.v1.platform_users import PlatformUsersRouter
from app.api.v1.policy import PolicyRouter
from app.api.v1.agent_outputs import OutputRouter
from app.api.v1.agent_data import AgentDataRouter
from app.api.v1.data_types import DataTypeRouter
from app.api.v1.results import ResultRouter
from app.api.v1.scheduling import ScheduleRouter
from app.api.v1.scripts import ScriptsRouter
from app.api.v1.setup import SetupRouter
from app.api.v1.system_config import AuthRouter, SystemConfigRouter
from app.api.v1.decision_tools import DecisionToolsRouter
from app.api.v1.system_one import SystemOneRouter
from app.api.v1.skills import SkillRouter
from app.api.v1.sops import SopRouter
from app.api.v1.telemetry import TelemetryRouter
from app.api.v1.user_access_requests import AccessRequestsRouter
from app.api.v1.user_groups import GroupsRouter
from app.api.v1.user_roles import RolesRouter
from app.api.v1.user_tags import TagsRouter

router = APIRouter()

# Public endpoints
router.include_router(SetupRouter)

# Auth endpoints
router.include_router(AuthRouter)

# Tenant auth endpoints (public discovery + authenticated memberships)
from app.api.v1.auth_tenant import TenantAuthRouter  # noqa: E402

router.include_router(TenantAuthRouter)

# Password recovery (public, account-scoped) + authenticated password change
from app.api.v1.auth_password import AuthPasswordRouter  # noqa: E402

router.include_router(AuthPasswordRouter)

# Email verification: authenticated status + public resend/confirm
from app.api.v1.auth_verification import AuthVerificationRouter  # noqa: E402

router.include_router(AuthVerificationRouter)

# Platform admin console (tenant metadata, platform settings, security audit)
from app.api.v1.platform.email_integration import (  # noqa: E402
    PlatformEmailIntegrationRouter,
)
from app.api.v1.platform.settings import PlatformSettingsRouter  # noqa: E402
from app.api.v1.platform.tenants import (  # noqa: E402
    PlatformLicenseDefaultsRouter,
    PlatformTenantsRouter,
)
from app.api.v1.platform.audit import PlatformAuditRouter  # noqa: E402
from app.api.v1.platform.identity_providers import PlatformIdentityProvidersRouter  # noqa: E402

# ORDERING IS CRITICAL: the email-integration router must be included BEFORE
# the generic platform settings router.  The latter declares
# ``GET/PUT /platform/settings/{key}``, which matches any single segment and
# would otherwise swallow ``/platform/settings/email-integration`` as a setting
# key (returning a setting 404 instead of the integration view).
router.include_router(PlatformEmailIntegrationRouter)
router.include_router(PlatformSettingsRouter)
router.include_router(PlatformTenantsRouter)
router.include_router(PlatformLicenseDefaultsRouter)
router.include_router(PlatformAuditRouter)
router.include_router(PlatformIdentityProvidersRouter)

# Tenant self-service (settings, onboarding, members, invitations)
from app.api.v1.tenant import InvitationAcceptRouter, TenantRouter  # noqa: E402

router.include_router(TenantRouter)
router.include_router(InvitationAcceptRouter)

# System Config (identity providers, super admin management)
router.include_router(SystemConfigRouter)

# System One (TypeSafe Jev provider config)
router.include_router(SystemOneRouter)

# Decision tools (user-definable, tenant-scoped tools)
router.include_router(DecisionToolsRouter)

# Dashboard
router.include_router(DashboardRouter)

# Script registry (Software 3.0 workflow compilation)
router.include_router(ScriptsRouter)

# Certificate Authority (public CA cert endpoint + admin issue/revoke)
router.include_router(CertificatesRouter)

# Internal service-to-service endpoints (should be network-isolated in production)
router.include_router(InternalAuthRouter)
router.include_router(InternalPlatformTokenRouter)
router.include_router(InternalAgentClientRouter)
router.include_router(InternalAgentClientInvokeRouter)
router.include_router(InternalBootstrapRouter)
router.include_router(InternalCertificatesRouter)
router.include_router(InternalAuthorizationRouter)
router.include_router(InternalAgentDataRouter)
router.include_router(InternalSessionDataRouter)
router.include_router(InternalSystemToolsRouter)
router.include_router(InternalOptimizationToolsRouter)
router.include_router(InternalManagementToolsResolveRouter)
router.include_router(InternalManagementToolsMetaRouter)
router.include_router(InternalManagementToolsRouter)
router.include_router(InternalOutputsRouter)
router.include_router(InternalMcpProxyRouter)
router.include_router(SkillsDispatchRouter)
router.include_router(InternalScriptsRouter)
router.include_router(InternalLLMMockRouter)
router.include_router(InternalTokenHealthRouter)

# Identity & auth
router.include_router(RoleRouter)
router.include_router(PermissionRouter)
router.include_router(IdentityRouter)

# MCP Hub
router.include_router(McpServerRouter)
router.include_router(McpSessionRouter)
router.include_router(McpOAuthRouter)
router.include_router(McpToolRouter)

# API Integrations (shared tool registry — kind=api)
router.include_router(ApiIntegrationRouter)
router.include_router(ApiIntegrationVersionRouter)
router.include_router(ApiIntegrationSessionRouter)

# Skills & SOPs
router.include_router(SkillRouter)
router.include_router(SopRouter)

# Agents
router.include_router(AgentRoleRouter)
router.include_router(AgentIdentityRouter)
router.include_router(AgentOAuthRouter)
router.include_router(AgentJobRouter)
router.include_router(AgentTypeRouter)
router.include_router(AgentInstanceRouter)
router.include_router(ModelConfigRouter)
router.include_router(ModelUsageGuardrailRouter)
router.include_router(ModelAvailabilityRouter)
router.include_router(RuntimeControlRouter)

# API Keys
router.include_router(AdminApiKeyRouter)

# Third-party agent integration clients (input-interface-only access grants)
router.include_router(AdminAgentClientRouter)

# Data Types, Agent Data & Agent Outputs
router.include_router(DataTypeRouter)
router.include_router(AgentDataRouter)
router.include_router(OutputRouter)

# Supporting modules
router.include_router(ScheduleRouter)
router.include_router(ConversationRouter)
router.include_router(InterveneRouter)
router.include_router(ResultRouter)
router.include_router(NotificationRouter)

# Permission management
router.include_router(TagsRouter)
router.include_router(RolesRouter)
router.include_router(PolicyRouter)
router.include_router(GroupsRouter)
router.include_router(PlatformUsersRouter)
router.include_router(AccessRequestsRouter)

# Telemetry
router.include_router(TelemetryRouter)


@router.get("/ping")
async def ping() -> dict[str, str]:
    """Simple ping endpoint for API v1 liveness check."""
    return {"ping": "pong"}
