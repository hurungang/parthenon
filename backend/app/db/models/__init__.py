"""DB models package — import all models so Alembic autogenerate detects them."""
from app.db.models.identity import Identity, Permission, Role, RolePermission  # noqa: F401
from app.db.models.identity_provider_config import IdentityProviderConfig  # noqa: F401
from app.db.models.identity_provider_config_audit import IdentityProviderConfigAudit  # noqa: F401
from app.db.models.identity_provider_setup_state import IdentityProviderSetupState  # noqa: F401
from app.db.models.mcp_hub import (  # noqa: F401
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpTool,
    ToolPermission,
)
from app.db.models.api_integration import (  # noqa: F401
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiOperationSyncStatus,
    ApiSpecParseStatus,
    ApiSpecSourceFormat,
    ApiVersionStatus,
    HttpMethod,
)
from app.db.models.skills import Skill, SkillToolBinding, Sop, SopStep  # noqa: F401
from app.db.models.agents import (  # noqa: F401
    AgentIdentity,
    AgentInstance,
    AgentJob,
    AgentOutputType,
    AgentPlan,
    AgentPlanStatus,
    AgentResultValidationStatus,
    AgentRole,
    AgentRoleSkill,
    AgentRoleSOP,
    AgentTokenStatus,
    AgentType,
)
from app.db.models.intervene import (  # noqa: F401
    InterveneRequest,
    InterveneRequestStatus,
    InterveneResponse,
    InterventionType,
)
from app.db.models.agent_security import (  # noqa: F401
    AgentCertificateStatus,
    AgentInstanceCertificate,
    CertificateRevocationEntry,
    CertificateValidationLog,
    CertificateValidationOutcome,
    TokenRefreshLog,
    TokenRefreshOutcome,
)
from app.db.models.conversations import (  # noqa: F401
    ConversationSession,
    ConversationTurn,
    ToolCallRecord,
)
from app.db.models.conversation_activity import (  # noqa: F401
    ActivityState,
    ConversationActivity,
)
from app.db.models.conversation_turn_resume import (  # noqa: F401
    CheckpointPayloadKind,
    ConversationTurnCheckpoint,
    ConversationTurnResume,
    ResumeOutcome,
    ResumeState,
)
from app.db.models.results import (  # noqa: F401
    DecisionExecutionResult,
    DecisionExecutionStatus,
    DecisionOutcome,
    ResultRecord,
)
from app.db.models.system_one_provider_config import (  # noqa: F401
    SystemOneProviderConfig,
    SystemOneProviderType,
)
from app.db.models.decision_model_availability import (  # noqa: F401
    DecisionModelAvailability,
    DecisionModelAvailabilityDisabledReason,
)
from app.db.models.decision_tools import (  # noqa: F401
    DecisionQuestionType,
    DecisionTool,
    DecisionToolQuestion,
)
from app.db.models.agent_api_key import (  # noqa: F401
    AgentApiKey,
    ApiKeyUsageLog,
    ApiKeyStatus,
    ApiKeyUsageAction,
)
from app.db.models.agent_client import (  # noqa: F401
    AgentClient,
    AgentClientAction,
    AgentClientKeyType,
    AgentClientRateLimitWindow,
    AgentClientStatus,
    AgentClientUsageLog,
)
from app.db.models.agent_data_type import (  # noqa: F401
    AgentDataType,
    AgentDataTypeChildReference,
)
from app.db.models.agent_output import (  # noqa: F401
    AgentOutput,
    AgentOutputValidationStatus,
)
from app.db.models.agent_data import AgentData  # noqa: F401
from app.db.models.scheduling import JobExecution, ScheduledJob  # noqa: F401
from app.db.models.notifications import (  # noqa: F401
    ChannelProperty,
    GroupChannelMapping,
    NotificationChannel,
    NotificationEvent,
    NotificationLog,
    RecipientGroup,
)
from app.services.gateway.registry import GatewayEndpointRegistry  # noqa: F401

from app.db.models.token_health import TokenHealthCheck, TokenCheckOutcome, TokenHealthState  # noqa: F401

# User Permission Management models
from app.db.models.tag_definition import TagDefinition  # noqa: F401
from app.db.models.tag_value import TagValue  # noqa: F401
# Role is imported from identity.py only
from app.db.models.policy_statement import PolicyStatement  # noqa: F401
from app.db.models.policy_action import PolicyAction  # noqa: F401
from app.db.models.policy_resource import PolicyResource  # noqa: F401
from app.db.models.policy_tag_condition import PolicyTagCondition  # noqa: F401
from app.db.models.platform_user import EmailStatus, PlatformUser  # noqa: F401
from app.db.models.user_role import UserRole  # noqa: F401
from app.db.models.group import Group  # noqa: F401
from app.db.models.group_role import GroupRole  # noqa: F401
from app.db.models.user_group import UserGroup  # noqa: F401
from app.db.models.access_request_batch import AccessRequestBatch  # noqa: F401
from app.db.models.access_request import AccessRequest  # noqa: F401
from app.db.models.session_logs import ExecutionLogEntry  # noqa: F401
from app.db.models.model_guardrail_configuration import (  # noqa: F401
    ModelGuardrailConfiguration,
    ModelGuardrailPeriod,
    ModelUsageUnit,
)
from app.db.models.model_availability import (  # noqa: F401
    ModelAvailability,
    ModelAvailabilityDisabledReason,
)
from app.db.models.model_guardrail_evaluation import ModelGuardrailEvaluation  # noqa: F401
from app.db.models.model_usage_posture import ModelUsagePosture  # noqa: F401
from app.db.models.guardrail_threshold_event import GuardrailThresholdEvent  # noqa: F401
from app.db.models.agent_run_relationship import AgentRunRelationship  # noqa: F401
from app.db.models.tool_calls import (  # noqa: F401
    RuntimeToolCall,
    RuntimeToolCallRouteType,
    RuntimeToolCallSessionKind,
    RuntimeToolCallStatus,
)
from app.db.models.optimization_live_test import (  # noqa: F401
    OptimizationLiveTestRequest,
    OptimizationLiveTestStatus,
)
from app.db.models.termination_request import TerminationRequest  # noqa: F401
from app.db.models.termination_cascade_outcome import TerminationCascadeOutcome  # noqa: F401
from app.db.models.sop_recursion_validation_check import SopRecursionValidationCheck  # noqa: F401
from app.db.models.sop_recursion_validation_finding import SopRecursionValidationFinding  # noqa: F401

# Multi-tenant support models
from app.db.models.tenant import Tenant, TenantRole, TenantStatus  # noqa: F401
from app.db.models.tenant_membership import (  # noqa: F401
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.db.models.tenant_invitation import (  # noqa: F401
    TenantInvitation,
    TenantInvitationStatus,
)
from app.db.models.tenant_audit_event import (  # noqa: F401
    TenantAuditActorType,
    TenantAuditEvent,
    TenantAuditEventType,
)
from app.db.models.platform_setting import (  # noqa: F401
    PlatformSetting,
    PlatformSettingCategory,
)
from app.db.models.tenant_setting import TenantSetting  # noqa: F401
from app.db.models.tenant_license import (  # noqa: F401
    LicenseTier,
    TenantLicense,
)
from app.db.models.license_tier_default import LicenseTierDefault  # noqa: F401
from app.db.models.tenant_quota_usage import (  # noqa: F401
    QuotaType,
    TenantQuotaUsage,
)
from app.db.models.tenant_data_key import (  # noqa: F401
    TenantDataKey,
    TenantDataKeyScope,
    TenantDataKeyStatus,
)
from app.db.models.key_rotation_run import (  # noqa: F401
    KeyRotationRun,
    KeyRotationScope,
    KeyRotationStatus,
)

# Platform-scoped email integration, delivery evidence and account verification
# requests — all tenant-less by design (see docs change platform-email-integration)
from app.db.models.platform_email_integration import (  # noqa: F401
    PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY,
    PlatformEmailIntegration,
    PlatformEmailIntegrationProperty,
    PlatformEmailProviderFamily,
)
from app.db.models.platform_email_delivery import (  # noqa: F401
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.email_verification_request import (  # noqa: F401
    EmailVerificationRequest,
    EmailVerificationRequestSource,
    EmailVerificationRequestStatus,
)
from app.db.models.password_reset_request import (  # noqa: F401
    PasswordResetRequest,
    PasswordResetSource,
    PasswordResetStatus,
)

# Software 3.0 Agent Framework — script registry and compiled execution models
from app.db.models.script_registry import (  # noqa: F401
    FallbackEvent,
    FallbackResultingAction,
    FallbackTriggerReason,
    RepairAttempt,
    RepairRetryOutcome,
    ScriptDefinition,
    ScriptHealthStatus,
    ScriptLifecycleStatus,
    ScriptVersion,
    VerificationComparisonOutcome,
    VerificationRun,
    VerificationVerdict,
)
from app.db.models.script_execution import (  # noqa: F401
    ScriptExecutionOutcome,
    ScriptExecutionRecord,
)
from app.db.models.llm_mocking import (  # noqa: F401
    LLMMockRecording,
    MockInteractionKind,
)
from app.db.models.script_registry import SandboxValidationStatus  # noqa: F401
from app.db.models.optimized_plan import (  # noqa: F401
    OptimizedImplementationPlan,
    OptimizedPlanStatus,
)
from app.db.models.command_prompt import (  # noqa: F401
    CommandPrompt,
)
