/**
 * Shared TypeScript type definitions for the Parthenon platform.
 */

import type { ResumeOutcome, ResumeState } from '../utils/resumeState'

export type { ResumeOutcome, ResumeState }

// ── Identity & Auth ────────────────────────────────────────────────────────────

export type RoleType = 'user' | 'agent' | 'both'
export type IdentityType = 'user' | 'agent'

export interface Permission {
  id: string
  name: string
  resource: string
  action: string
  description: string | null
  created_at: string
}

export interface Role {
  id: string
  name: string
  description: string | null
  role_type: RoleType
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface Identity {
  id: string
  subject: string
  email: string | null
  display_name: string | null
  identity_type: IdentityType
  role_id: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

// ── MCP Hub ────────────────────────────────────────────────────────────────────

export type McpServerStatus = 'draft' | 'active' | 'inactive' | 'error'
export type McpServerKind = 'mcp' | 'api'
export type McpSessionAuthType = 'api_key' | 'bearer_token' | 'basic_auth' | 'oauth2' | 'none' | 'passthrough'
/**
 * How an MCP session expects to be given credentials — a configuration-time
 * declaration read by the save-time binding guard, never inferred at run time.
 */
export type CredentialRequirement = 'platform_held' | 'per_identity' | 'none'

export interface McpServer {
  id: string
  name: string
  slug: string
  description: string | null
  /** Source kind of the shared tool server (mcp | api). */
  kind?: McpServerKind
  base_url: string
  status: McpServerStatus
  last_synced_at: string | null
  session_count: number
  /** FIX-20261101-090438: system-managed entities (system/decision/cc) — UI hides lifecycle actions. */
  is_system_managed?: boolean
  created_at: string
  updated_at: string
}

export interface McpSession {
  id: string
  server_id: string
  name: string
  description: string | null
  auth_type: McpSessionAuthType
  identity_subject: string | null
  is_active: boolean
  is_default: boolean
  identity_binding: Record<string, unknown> | null
  credential_config: Record<string, unknown> | null
  /** Effective per-configuration credential declaration (read model). */
  credential_requirement?: CredentialRequirement
  oauth_expires_at: string | null
  oauth_refresh_expires_at: string | null
  requires_reauth: boolean
  last_refresh_error: string | null
  created_at: string
  updated_at: string
}

export type ToolAvailability = 'available' | 'unavailable'

export interface McpTool {
  id: string
  server_id: string
  server_slug?: string
  server_name?: string
  /** Owner metadata for the shared tool registry (MCP server or API integration). */
  server_kind?: McpServerKind
  server_status?: McpServerStatus
  availability?: ToolAvailability
  is_available?: boolean
  name: string
  original_name: string
  description: string | null
  input_schema: Record<string, unknown> | null
  is_active: boolean
  /** Null/absent = inherit the owning server's effective requirement. */
  requires_per_identity_credentials?: boolean | null
  created_at: string
  updated_at: string
}

export interface ToolPermission {
  id: string
  tool_id: string
  role_id: string
  created_at: string
}

export interface SyncResult {
  server_id: string
  tools_added: number
  tools_updated: number
  tools_deactivated: number
  total_active: number
  warnings: string[]
}

// ── Skills & SOPs ──────────────────────────────────────────────────────────────

export type SopStepType = 'skill_invocation' | 'agent_delegation'

export interface SkillToolBindingInfo {
  /** FIX-20261102-062047: lets the editor map bindings to picker selections. */
  tool_id?: string | null
  name: string
  original_name?: string | null
  server_slug?: string | null
  server_name?: string | null
}

export interface Skill {
  id: string
  name: string
  description: string | null
  instructions?: string | null
  instructions_with_tools?: string | null
  is_active: boolean
  is_system: boolean
  tool_ids: string[]
  tool_bindings?: SkillToolBindingInfo[]
  created_at: string
  updated_at: string
}

export interface SkillWorkflowToolInput {
  id?: string | null
  name: string
  description?: string | null
  input_schema?: Record<string, unknown> | null
}

export interface SkillWorkflowGenerateRequest {
  description: string
  selected_tools: SkillWorkflowToolInput[]
}

export interface SkillWorkflowGenerateResponse {
  workflow: string
  model_id: string
}

export interface SkillWorkflowPreviewRequest {
  workflow: string
  description?: string | null
  selected_tools: SkillWorkflowToolInput[]
}

export interface SkillWorkflowPreviewResponse {
  instruction_file: string
  model_id: string
  selected_tools: SkillWorkflowToolInput[]
}

export interface SopStep {
  id: string
  sop_id: string
  order: number
  step_type: SopStepType
  skill_id: string | null
  target_agent_type_id: string | null
  step_config: Record<string, unknown> | null
  name: string | null
  description: string | null
  created_at: string
}

export interface Sop {
  id: string
  name: string
  description: string | null
  instructions: string | null
  is_active: boolean
  created_at: string
  updated_at: string
  required_skill_ids?: string[]
}

export interface SopDetail extends Sop {
  steps: SopStep[]
}

export interface SopWorkflowStepInput {
  order: number
  step_type: SopStepType
  skill_id?: string | null
  target_agent_type_id?: string | null
  name?: string | null
  description?: string | null
}

export interface SopWorkflowGenerateRequest {
  description: string
  steps: SopWorkflowStepInput[]
}

export interface SopWorkflowGenerateResponse {
  workflow: string
  model_id: string
}

export interface SopWorkflowPreviewRequest {
  workflow: string
  description?: string | null
  steps: SopWorkflowStepInput[]
}

export interface SopWorkflowPreviewResponse {
  instruction_file: string
  model_id: string
  steps: SopWorkflowStepInput[]
}

// ── Agents ─────────────────────────────────────────────────────────────────────

export type AgentInstanceStatus = 'created' | 'active' | 'closed' | 'error'
export type AgentIdentityType = 'realm_user'
export type AgentIdentityStatus = 'active' | 'suspended' | 'deprovisioned'
/**
 * What backs an agent identity.
 *
 * - `provider_backed` — an OIDC principal backed by the tenant's identity
 *   provider; token/realm/refresh attributes are meaningful.
 * - `built_in` — a token-free, provider-free principal created inside
 *   Parthenon for evaluation. It holds no credentials and never expires.
 *
 * Payloads that predate the discriminator (or omit it) read as
 * `provider_backed` — see `identityKindOf` in `utils/agentIdentityUtils.ts`.
 */
export type AgentIdentityKind = 'provider_backed' | 'built_in'
export type AgentJobStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'terminated'
  | 'waiting_for_human'
/** Input contract types. `text` = free-text input described by `input_description`. */
export type AgentInputType = 'none' | 'typed' | 'conversation' | 'text'
/**
 * Stored result type of an agent type. The selectable vocabulary is only
 * `typed` / `text` (contract vocabulary simplification); `auto`, `markdown`
 * and `json` are LEGACY stored values readable from cached rows — the
 * frontend maps all of them to `text` (see `normaliseStoredResultType`).
 */
export type AgentOutputType = 'auto' | 'typed' | 'markdown' | 'text' | 'json'
/**
 * Normalised declared result type (server-resolved; legacy `auto`/`markdown`/
 * `json` already adapted to `text`). This is the vocabulary every result
 * surface displays.
 */
export type DeclaredResultType = 'typed' | 'text'
/** Contract verdict recorded on a result envelope. */
export type ResultValidationStatus = 'not_applicable' | 'valid' | 'validation_error'

export interface AgentRole {
  id: string
  name: string
  description: string | null
  sop_ids: string[]
  skill_ids: string[]
  allowed_identity_types: string[]
  created_at: string
  updated_at: string
}

export interface AgentIdentity {
  id: string
  name: string
  /** Kind discriminator; absent legacy payloads read as `provider_backed`. */
  identity_kind?: AgentIdentityKind
  identity_type: AgentIdentityType
  realm_name: string | null
  realm_username: string | null
  status: AgentIdentityStatus
  token_expires_at: string | null
  has_refresh_token: boolean
  refresh_token_expires_at: string | null
  token_status?: string | null
  created_at: string
  updated_at: string
}

export interface AgentJob {
  id: string
  agent_type_id: string
  triggered_by_user_id: string | null
  input_data: Record<string, unknown> | null
  status: AgentJobStatus
  started_at: string | null
  completed_at: string | null
  output_data: Record<string, unknown> | string | null
  error_message: string | null
  conversation_history: Array<{ role: string; content: string }> | null
  stop_category?: string | null
  stop_reason?: string | null
  stop_details?: Record<string, unknown> | null
  created_at: string
  agent_type_name?: string
  triggered_by_user_name?: string
  output_id?: string | null // FK to AgentOutput for typed outputs
  output_type?: AgentOutputType | null // Resolved from AgentType
  /** Dedicated optimization run (optimize-and-verify command), not a business run. */
  is_optimization?: boolean
  /** Envelope facts (task 3.12): declared result type + validation verdict. */
  declared_result_type?: DeclaredResultType | null
  result_validation_status?: ResultValidationStatus | null
}

export interface ToolCallRoute {
  tool_name: string
  mcp_slug: string
  called_at: string | null
  /** Routing path the call took (RuntimeToolCall.route_type: system/mcp/a2a).
   *  Null for legacy chat-sourced rows that predate the runtime store. */
  route_type?: 'system' | 'mcp' | 'a2a' | null
}

export interface RuntimeTopologyNode {
  session_id: string
  agent_type_id: string
  agent_type_name: string | null
  // Phase 3.13/3.16: status is now a free-form string.  For
  // kind="agent" it carries the AgentJobStatus (queued/running/
  // completed/failed/terminated).  For kind="conversation" it
  // carries the runtime ConversationStatus (active/sleep/closed/
  // archived/error).  For kind="instance" it carries the
  // AgentInstanceStatus (created/active/closed/error).
  status: string
  depth_from_root: number
  parent_session_id: string | null
  started_at: string | null
  created_at: string
  termination_category: string | null
  // Phase 3.13/3.16: distinguishes agent runs ("agent"),
  // conversation sessions ("conversation"), and agent instances
  // ("instance").  Defaults to "agent" for backwards
  // compatibility with older payloads.
  kind?: 'agent' | 'conversation' | 'instance'
  // Phase 3.13: optional human-friendly title for conversation
  // nodes (auto-generated conversation name).
  title?: string | null
  // Whether this node has a pending human-intervention request.
  needs_intervention?: boolean
  // Trigger provenance: who/what triggered this node.
  trigger_source?: 'user' | 'schedule' | 'delegated' | 'client' | 'unknown'
  // Human-readable trigger source label (user display name, schedule name,
  // or client name).
  trigger_source_label?: string | null
  trigger_user_label?: string | null
  trigger_user_id?: string | null
  schedule_id?: string | null
  schedule_cron?: string | null
  schedule_description?: string | null
  // The client entity's own details (client-triggered nodes only).
  trigger_client_id?: string | null
  trigger_client_name?: string | null
  // Tool-call history (latest first), each resolved to an MCP server slug.
  tool_calls?: ToolCallRoute[]
}

export interface RuntimeTopologyEdge {
  parent_session_id: string
  child_session_id: string
  depth_from_root: number
}

export interface RuntimeTopologyProjection {
  nodes: RuntimeTopologyNode[]
  edges: RuntimeTopologyEdge[]
  root_session_ids: string[]
}

export type TerminationScope = 'node_only' | 'cascade_subtree'
export type TerminationPermissionEvaluationOutcome = 'allowed' | 'denied'
export type TerminationRequestStatus =
  | 'accepted'
  | 'rejected'
  | 'completed'
  | 'partially_completed'
  | 'failed'
export type TerminationOutcome =
  | 'terminated'
  | 'already_completed'
  | 'not_found'
  | 'permission_denied'
  | 'failed'

export interface RuntimeTerminationRequestPayload {
  target_session_id: string
  termination_scope: TerminationScope
  operator_reason?: string
}

export interface RuntimeTerminationRequest {
  id: string
  requested_by_user_id: string
  target_agent_job_id: string
  termination_scope: TerminationScope
  permission_evaluation_outcome: TerminationPermissionEvaluationOutcome
  permission_evaluation_reason: string | null
  request_status: TerminationRequestStatus
  requested_at: string
  completed_at: string | null
}

export interface RuntimeTerminationCascadeOutcome {
  id: string
  termination_request_id: string
  affected_agent_job_id: string
  cascade_level: number
  termination_outcome: TerminationOutcome
  outcome_reason: string | null
  processed_at: string
}

export type ModelUsagePosturePeriod = 'hour' | 'day' | 'week' | 'month'
export type ModelGuardrailPeriod = ModelUsagePosturePeriod
export type ModelUsagePostureState = 'within_limit' | 'approaching_limit' | 'breached'
export type ModelGuardrailEnforcementPosture = 'terminate' | 'observe_only'
export type ModelUsageUnit = 'k' | 'tokens'

export interface ModelUsageGuardrailLimit {
  id: string
  model_config_id: string
  model_id: string
  model_name: string
  period: ModelGuardrailPeriod
  limit_value: number
  enforcement_posture: ModelGuardrailEnforcementPosture
  unit: ModelUsageUnit
  is_active: boolean
  details: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface ModelUsagePosture {
  id: string
  model_guardrail_configuration_id: string
  model_id: string
  posture_period: ModelUsagePosturePeriod
  usage_value: number
  limit_value: number
  posture_state: ModelUsagePostureState
  observed_at: string
  details: Record<string, unknown>
}

export type ModelAvailabilityDisabledReason = 'manual' | 'vendor_cascaded'

export interface ModelAvailabilityEntry {
  model_name: string
  is_disabled: boolean
  disabled_reason: ModelAvailabilityDisabledReason | null
  guardrails: ModelUsageGuardrailLimit[]
}

export interface VendorAvailabilityNode {
  vendor_config_id: string
  vendor_display_name: string
  is_disabled: boolean
  models: ModelAvailabilityEntry[]
}

export type ModelAvailabilityHierarchy = VendorAvailabilityNode[]

export interface PreflightAvailabilityOutcome {
  allowed: boolean
  reason: string | null
  blocked_by: ModelAvailabilityDisabledReason | null
}

export type AgentPlanStatus = 'pending' | 'success' | 'failed'

export interface PlanStep {
  order: number
  /** Optional parent step ``order`` — flat steps render as a tree when set. */
  parent_order?: number | null
  type: string
  name: string
  description: string | null
  /** Script linkage (E4a): present when the step is backed by a compiled script. */
  script_definition_id?: string | null
  script_version_id?: string | null
}

export interface TopologyNode {
  id: string
  type: string
  label: string
  meta?: Record<string, unknown>
  usage?: string
  /**
   * Zoned topology (agent panel): id of the zone band this node renders in.
   * Zones are declared via the renderer's `zones` prop; nodes are grouped
   * into tinted, labeled zone bands laid out left → right.
   */
  zone?: string
  /**
   * Zoned topology (agent panel): the node renders INSIDE this container
   * node's boundary (containment semantics — no edge is drawn).
   */
  containedIn?: string
  /** Zoned topology (agent panel): nodes sharing a group id render inside a shared labeled group box. */
  group?: string
  /** Display label of the group box (defaults to the group id). */
  groupLabel?: string
  /** Accent colour of the group box stroke/label (defaults to a neutral slate). */
  groupColor?: string
  /** Small caption rendered with the node (e.g. "signs in as" inside the agent boundary). */
  caption?: string
  /**
   * Optional explicit accent colour overriding the node-type colour map
   * (zoned panel mode: per-capability deterministic border colours whose
   * matching route connectors reuse the same colour).
   */
  accentColor?: string
  /**
   * Token health badge state (token-expiry-alerting): 'expiring' renders a
   * warning badge, 'expired' an error badge; omit for healthy/unknown.
   */
  tokenHealth?: 'expiring' | 'expired'
  /**
   * Zoned topology (agent panel): id of the parent node this node renders
   * BENEATH as an indented tree child inside its group box (e.g. a skill
   * composed by a SOP). The parent's composition edges route as tree/folder
   * elbow connectors into the child's left edge. Must reference a node in
   * the same zone + group to take effect.
   */
  childOf?: string
  /**
   * Loading state (zoned topology): `true` while the referenced entity is
   * still being resolved (its request is in flight). The renderer swaps the
   * entity icon for an accessible spinner and draws the supplied loading
   * label instead of any id — the node geometry stays identical so the graph
   * does not jump when the data arrives. Distinct from `usage: 'empty'`
   * (a genuinely unfilled slot) and from a resolved-but-missing reference.
   */
  pending?: boolean
}

export interface TopologyEdge {
  source: string
  target: string
  label?: string
  /**
   * Edge semantics: 'solid' (equipped-with), 'dotted' (role grants
   * permission), 'dashed' (call path via the Communication Hub / platform
   * messaging). The shared renderer maps each style to a distinct
   * colour + dash pattern documented in the topology legend.
   */
  style?: string
  /**
   * Optional explicit stroke colour overriding the style-semantics colour
   * (zoned panel mode: per-capability route connectors reuse their source
   * capability node's deterministic border colour).
   */
  color?: string
}

/**
 * Zone band declaration for zoned topology rendering (agent panel —
 * ① Configuration / ② Capabilities / ③ Tools prototype design; the
 * Communication Hub renders as a vertical bar between ② and ③).
 */
export interface TopologyZone {
  id: string
  title: string
  subtitle?: string
  /** Zone background tint (hex colour). */
  tint: string
  /** Zone border colour (hex colour); also used for the zone title text. */
  border: string
  /** Render the zone border dashed (runtime preview zone). */
  dashed?: boolean
}

export interface AgentPlan {
  id: string
  agent_type_id: string
  plan_steps: PlanStep[]
  topology_nodes: TopologyNode[]
  topology_edges: TopologyEdge[]
  generation_status: AgentPlanStatus
  generation_error: string | null
  agent_config_hash: string | null
  generated_at: string | null
}

export interface SopBinding {
  id: string
  sop_id: string
  sop_name: string
  order: number
  created_at: string
}

export interface SkillBinding {
  id: string
  skill_id: string
  skill_name: string
  order: number
  created_at: string
}

export interface SopBindingInput {
  sop_id: string
  order: number
}

export interface SkillBindingInput {
  skill_id: string
  order: number
}

/**
 * One bound MCP server whose effective credential requirement is
 * `per_identity`. Surfaced on the agent-type read model so the form can warn
 * that a built-in identity cannot satisfy it — no extra endpoint.
 */
export interface CredentialRequirementServer {
  server_id: string
  server_name: string
  server_slug?: string | null
  requirement: CredentialRequirement
  /** Bound tool names reaching this server where known. */
  tools: string[]
}

export interface AgentType {
  id: string
  name: string
  description: string | null
  identity_id: string | null
  /** Kind/status of the bound identity (builtin-agent-identities read view). */
  identity_kind?: AgentIdentityKind | null
  identity_status?: AgentIdentityStatus | null
  /** Bound servers requiring per-identity credentials (empty when unset). */
  per_identity_credential_servers?: CredentialRequirementServer[]
  role_id: string | null
  model_id: string | null
  system_instruction: string | null
  input_type: AgentInputType
  /** Required when `input_type === 'text'` — explains what to provide. */
  input_description?: string | null
  input_schema: Record<string, unknown> | null
  output_type: AgentOutputType
  output_schema: Record<string, unknown> | null
  output_data_type_id: string | null
  output_data_type_name: string | null
  /** Optional input contract data type (task 2.7 read fields). */
  input_data_type_id?: string | null
  input_data_type_name?: string | null
  input_data_type_slug?: string | null
  /** Normalised declared result type — legacy `auto` already adapted. */
  declared_result_type?: DeclaredResultType
  is_conversational?: boolean
  /** Legacy markers (read-only; stored values are never rewritten). */
  legacy_contract?: boolean
  legacy_reasons?: string[]
  legacy_auto?: boolean
  typed_without_data_type?: boolean
  legacy_input_schema?: boolean
  legacy_output_schema?: boolean
  input_data_type_guided_representable?: boolean | null
  output_data_type_guided_representable?: boolean | null
  sop_bindings?: SopBinding[]
  skill_bindings?: SkillBinding[]
  guardrail_max_iterations?: number
  guardrail_max_delegation_depth?: number
  guardrail_max_delegated_steps?: number
  guardrail_execution_timeout_seconds?: number
  guardrail_token_budget?: number | null
  guardrail_token_enforcement_mode?: 'observe' | 'enforce'
  guardrail_token_fallback_mode?: 'observe_and_log' | 'stop_on_next_hard_guardrail'
  guardrail_conversational_token_visibility_mode?: 'enabled' | 'disabled'
  guardrail_conversational_continuation_policy?: 'allow'
  /** True when the implementation plan predates the latest config change. */
  plan_stale?: boolean
  /** The latest ready optimized plan predates an impacting config change. */
  optimized_plan_stale?: boolean
  is_active: boolean
  is_system?: boolean
  created_at: string
  updated_at: string
  plan?: AgentPlan | null
}

export interface GuardrailUsage {
  policySnapshotId: string | null
  cumulativeIterations: number | null
  maxIterations: number | null
  delegatedSteps: number | null
  maxDelegatedSteps: number | null
  delegationDepth: number | null
  maxDelegationDepth: number | null
  elapsedSeconds: number | null
  tokenUsageCurrentSession: number | null
  tokenBudget: number | null
  executionTimeoutSeconds: number | null
}

export type ModelProviderType =
  | 'openai'
  | 'anthropic'
  | 'litellm_proxy'
  | 'azure_openai'
  | 'gemini'
  | 'mistral'
  | 'cohere'
  | 'groq'
  | 'together'
  | 'fireworks'
  | 'perplexity'
  | 'deepseek'

export interface ModelConfig {
  id: string
  display_name: string
  provider_type: ModelProviderType
  api_base_url: string | null
  has_credentials: boolean
  enabled_models: string[]
  created_at: string
  updated_at: string
}

export interface WorkflowGenerationModelOption {
  model_id: string
  config_id: string
  config_display_name: string
  provider_type: ModelProviderType
}

export interface WorkflowGenerationModelConfig {
  selected_model_id: string | null
  options: WorkflowGenerationModelOption[]
}

export type AssistantModelOption = WorkflowGenerationModelOption

export interface AssistantModelConfig {
  selected_model_id: string | null
  options: AssistantModelOption[]
}

export interface AssistantModelConfigUpdate {
  model_id: string | null
}

export interface ExecutionLogRead {
  id: string
  session_id: string
  system_instruction: string | null
  user_prompt: string | null
  logged_at: string
}

export interface AgentInstance {
  id: string
  agent_type_id: string
  status: AgentInstanceStatus
  session_handle: string
  initiator_subject: string | null
  created_at: string
  closed_at: string | null
}

// ── Scheduling ─────────────────────────────────────────────────────────────────

export type JobStatus = 'active' | 'paused' | 'deleted'
export type JobTargetType = 'agent'
export type ExecutionStatus = 'success' | 'failure' | 'running'

export interface ScheduledJob {
  id: string
  name: string
  description: string | null
  cron_expression: string
  target_type: JobTargetType
  target_id: string
  payload: Record<string, unknown> | null
  status: JobStatus
  scheduler_job_id: string | null
  created_at: string
  updated_at: string
}

export interface LinkedAgentSession {
  id: string
  status: AgentJobStatus
  output_data: Record<string, unknown> | string | null
  error_message: string | null
  started_at: string | null
  completed_at: string | null
  agent_type_name: string | null
}

export interface JobExecution {
  id: string
  job_id: string
  status: ExecutionStatus
  error: string | null
  result: Record<string, unknown> | null
  started_at: string
  finished_at: string | null
  agent_session: LinkedAgentSession | null
}

// ── Conversations ──────────────────────────────────────────────────────────────

export type ConversationStatus = 'active' | 'closed' | 'archived' | 'error'
export type TurnRole = 'user' | 'agent' | 'tool' | 'system'
export type TurnType = 'message' | 'intervene_request' | 'intervene_response'

export interface ToolCallRecord {
  id: string
  turn_id: string
  tool_name: string
  tool_input: Record<string, unknown> | null
  tool_output: Record<string, unknown> | null
  error: string | null
  duration_ms: number | null
  created_at: string
}

export interface ConversationTurn {
  id: string
  session_id: string
  role: TurnRole
  turn_type: TurnType
  content: string
  intervene_request_id: string | null
  token_count: number | null
  created_at: string
  tool_calls: ToolCallRecord[]
}

export interface ConversationSessionCreate {
  agent_type_id: string
}

export interface ConversationSession {
  id: string
  agent_type_id: string | null
  triggered_by_user_id: string | null
  agent_job_id: string | null
  title: string | null
  channel: string
  status: ConversationStatus
  turn_count: number
  created_at: string
  updated_at: string
  closed_at: string | null
  guardrail_usage?: Record<string, unknown> | null
  /** Durable paused-turn projection (null/absent for sessions that never
   * paused). Server-projected — never derived client-side. */
  resume_state?: ResumeState | null
  resume_outcome?: ResumeOutcome | null
  resume_expires_at?: string | null
}

export interface ConversationSessionDetail extends ConversationSession {
  turns: ConversationTurn[]
}

// ── Results ────────────────────────────────────────────────────────────────────

export interface ResultRecord {
  id: string
  agent_type_id: string | null
  agent_instance_id: string | null
  conversation_session_id: string | null
  title: string | null
  content_type: string
  payload: Record<string, unknown>
  tags: string[] | null
  created_at: string
}

// ── Notifications ──────────────────────────────────────────────────────────────

export type ChannelType = 'SMTP' | 'SENDGRID' | 'RESEND' | 'TEAMS_WEBHOOK' | 'SLACK_WEBHOOK'
export type DeliveryStatus = 'pending' | 'delivered' | 'failed'
export type SourceType = 'SOP' | 'AGENT' | 'MANUAL'

export interface ChannelPropertyRead {
  id: string
  key: string
  is_secret: boolean
  value?: string | null  // Only populated for non-secret properties
}

export interface ChannelPropertyWrite {
  key: string
  value: string
  is_secret: boolean
}

export interface NotificationChannel {
  id: string
  name: string
  channel_type: ChannelType
  description: string | null
  is_active: boolean
  created_at: string
  updated_at: string
  properties: ChannelPropertyRead[]
}

export interface GroupChannelMappingRead {
  id: string
  channel_id: string
}

export interface RecipientGroup {
  id: string
  name: string
  slug: string
  description: string | null
  is_active: boolean
  created_at: string
  updated_at: string
  channel_mappings: GroupChannelMappingRead[]
}

export interface NotificationLog {
  id: string
  group_id: string | null
  channel_id: string
  source_type: SourceType
  source_id: string | null
  subject: string | null
  body: string
  recipient: string | null
  status: DeliveryStatus
  error: string | null
  metadata_: Record<string, unknown> | null
  created_at: string
  delivered_at: string | null
}

export interface NotificationEvent {
  id: string
  channel_id: string
  subject: string | null
  body: string
  recipient: string | null
  status: DeliveryStatus
  error: string | null
  created_at: string
  delivered_at: string | null
}

// ── Gateway ────────────────────────────────────────────────────────────────────

export interface GatewayRoute {
  id: string
  agent_type_id: string
  http_base_path: string
  created_at: string
}

export interface GatewayInitResponse {
  session_handle: string
  instance_id: string
  agent_type_id: string
}

export interface GatewayRequestResponse {
  response: string
  instance_id: string
  session_handle: string
  has_question: boolean
}

// ── Agent Data Types ───────────────────────────────────────────────────────────

/**
 * Field types of a data type definition. `child` references another data type
 * (one level only — the child must not itself carry child references). `text`
 * is a multi-line free-text string (`x-parthenon-multiline` in the canonical
 * schema).
 */
export type DataTypeFieldType = 'string' | 'text' | 'number' | 'boolean' | 'date' | 'datetime' | 'enum' | 'child'

export interface EnumValueDef {
  value: string
  description?: string | null
}

/** Legacy plain strings and described object values are both valid. */
export type EnumValue = string | EnumValueDef

export function enumPlainValues(values: EnumValue[] | null | undefined): string[] {
  if (!values) return []
  return values.map((v) => (typeof v === 'string' ? v : v.value))
}

export function enumValueDescriptions(
  values: EnumValue[] | null | undefined,
): Record<string, string | null> {
  const result: Record<string, string | null> = {}
  for (const v of values ?? []) {
    if (typeof v === 'string') result[v] = null
    else result[v.value] = v.description ?? null
  }
  return result
}

export interface AgentDataTypeField {
  name: string
  description?: string
  type: DataTypeFieldType
  enum_values?: EnumValue[] | null
  required?: boolean
  default?: string | number | boolean | null
  /** When true the field holds a LIST of the field's type (primitive or child records). */
  is_list?: boolean
  /** Referenced data type id when ``type === 'child'`` (stored by id, not name). */
  child_data_type_id?: string | null
  /** Readability-only mirror of the child's slug. */
  child_data_type_slug?: string | null
}

/** The canonical JSON Schema definition (source view) of a data type. */
export type CanonicalSchema = Record<string, unknown>

/**
 * One child-reference projection row where the viewed data type is the PARENT
 * (i.e. this data type embeds another data type as a field).
 */
export interface DataTypeChildReference {
  id: string | null
  field_name: string
  is_list: boolean
  child_data_type_id: string
  child_data_type_name: string | null
  child_data_type_slug: string | null
}

/** Where a parent data type references the viewed data type (field + list flag). */
export interface DataTypeParentFieldReference {
  field_name: string
  is_list: boolean
}

/** A data type that references the viewed data type as a child. */
export interface DataTypeParentReference {
  id: string
  name: string
  fields: DataTypeParentFieldReference[]
}

/** A registry consumer (agent type or decision tool) by id and name. */
export interface DataTypeConsumer {
  id: string
  name: string
}

/**
 * Expanded usage information for a data type (``?usage=true`` or the detail
 * response). Parents, agent types (split input/output) and decision tools are
 * all named so the delete dialog and edit warnings need no further calls.
 */
export interface DataTypeUsageInfo {
  /** Backward-compatible alias of ``output_agent_types``. */
  referencing_agent_types: DataTypeConsumer[]
  output_agent_types: DataTypeConsumer[]
  input_agent_types: DataTypeConsumer[]
  parent_data_types: DataTypeParentReference[]
  decision_tools: DataTypeConsumer[]
  child_references: DataTypeChildReference[]
  total_dependents: number
}

/** One field-specific problem returned by the validate-source route. */
export interface DataTypeProblem {
  field: string | null
  message: string
}

/** Validate-only response for a source-mode definition (no persistence). */
export interface DataTypeValidateSourceResponse {
  valid: boolean
  is_guided_representable: boolean
  schema: CanonicalSchema | null
  fields: AgentDataTypeField[]
  problems: DataTypeProblem[]
}

export interface AgentDataType {
  id: string
  name: string
  slug: string
  description: string | null
  fields: AgentDataTypeField[]
  /** Canonical JSON Schema definition (``schema`` on the wire). */
  schema?: CanonicalSchema | null
  /** Version marker of the canonical definition. */
  schema_version?: number
  /** Whether the guided fields editor can fully display the definition. */
  is_guided_representable?: boolean
  /** Child-reference rows where this data type is the parent. */
  child_references?: DataTypeChildReference[]
  /** Number of child references (also present on non-expanded list rows). */
  child_reference_count?: number
  /** Parent data types referencing this type as a child. */
  dependent_parents?: DataTypeParentReference[]
  /** Expanded consumer usage (present on detail and ``?usage=true`` rows). */
  usage?: DataTypeUsageInfo | null
  created_at: string
  updated_at: string
}

/** Legacy consumer reference shape (pre-change); kept for compatibility. */
export interface ReferencingAgentType {
  id: string
  name: string
}

export interface DataTypeCreate {
  name: string
  slug: string
  description?: string | null
  /** Guided field list. Required unless ``schema`` is supplied. */
  fields?: AgentDataTypeField[]
  /** Canonical definition (source view). When supplied it is authoritative. */
  schema?: CanonicalSchema | string | null
}

export interface DataTypeUpdate {
  name?: string
  slug?: string
  description?: string | null
  /** Guided field list. Required unless ``schema`` is supplied. */
  fields?: AgentDataTypeField[]
  /** Canonical definition (source view). When supplied it is authoritative. */
  schema?: CanonicalSchema | string | null
}

export interface DataTypeValidateSourceRequest {
  /** Canonical definition (source view) to validate without persisting. */
  schema?: CanonicalSchema | string | null
}

export interface DataTypeListResponse {
  items: AgentDataType[]
  total: number
  page: number
  page_size: number
  /** Expanded usage map keyed by data type id (``?usage=true``). */
  usage?: Record<string, DataTypeUsageInfo>
  /** Pre-change referencing map; superseded by ``usage`` but still readable. */
  referencing_agent_types?: Record<string, ReferencingAgentType[]>
}

// ── Agent Outputs ──────────────────────────────────────────────────────────────

export interface AgentOutputResponse {
  id: string
  data_type_id: string
  data_type_name: string
  agent_type_id: string
  agent_type_name: string
  execution_session_id: string
  field_values: Record<string, unknown> | null
  validation_status: 'valid' | 'validation_error'
  raw_output: string | null
  created_at: string
  /** Declared result type recorded at execution time (task 3.12). */
  result_type?: string | null
}

export interface AgentOutputQueryParams {
  data_type_id?: string
  agent_type_id?: string
  date_from?: string
  date_to?: string
  page?: number
  page_size?: number
}

export interface AgentOutputListResponse {
  items: AgentOutputResponse[]
  total: number
  page: number
  page_size: number
}

export interface AgentOutputExportParams {
  data_type_id?: string
  agent_type_id?: string
  date_from?: string
  date_to?: string
}

// ── Auto Outputs (auto/markdown output_type, stored in AgentJob.output_data) ──

export interface AutoOutputItem {
  session_id: string
  agent_type_id: string
  agent_type_name: string | null
  output_preview: string | null
  created_at: string
  /** Envelope facts resolved at read time (task 3.12/3.13). */
  result_type?: string | null
  validation_status?: string | null
}

// ── Agent Data ─────────────────────────────────────────────────────────────────

export interface AgentDataResponse {
  id: string
  agent_type_id: string | null
  session_id: string | null
  conversation_session_id?: string | null
  data_name: string
  data_value: unknown
  data_type: string
  is_active: boolean
  created_at: string
  agent_type_name: string | null
}

export interface AgentDataQueryParams {
  data_name?: string
  agent_type_id?: string
  session_id?: string
  page?: number
  page_size?: number
}

export interface AgentDataListResponse {
  items: AgentDataResponse[]
  total: number
  page: number
  page_size: number
}

export interface AutoOutputListResponse {
  items: AutoOutputItem[]
  total: number
  page: number
  page_size: number
}

// ── Auth State ─────────────────────────────────────────────────────────────────

export interface AuthClaims {
  sub: string
  email?: string
  name?: string
  preferred_username?: string
  roles?: string[]
  /** Tenant slug this token is bound to (multi-tenancy only) */
  tenant?: string
  /** Platform-level role for super admin tokens (multi-tenancy only) */
  platform_role?: string
  /**
   * Marks a platform-issued account token (self-registered email+password
   * account). Platform-email verification deliberately keeps no email status
   * in the token — it can change mid-session and would go stale.
   */
  platform_account?: boolean
  exp: number
  iat: number
}

/** A tenant the authenticated user is an active member of (org picker). */
export interface TenantMembership {
  tenant_id: string
  tenant_slug: string
  tenant_name: string
  tenant_role: 'platform_admin' | 'tenant_admin' | 'member'
  is_default: boolean
}

/** The tenant bound to the current session (one session = one tenant). */
export interface ActiveTenant {
  id: string
  slug: string
  name: string
  role: 'platform_admin' | 'tenant_admin' | 'member'
}

/** Public branding info for a tenant resolved at sign-in. */
export interface PublicTenantInfo {
  slug: string
  name: string
  status: 'active' | 'suspended' | 'deleted'
  sign_in_ready: boolean
}

export interface TenantDiscovery {
  multi_tenancy_enabled: boolean
  tenant: PublicTenantInfo | null
}

// ── Licensing & Quotas (Phase 10) ─────────────────────────────────────────────

export type LicenseTier = 'free' | 'team' | 'enterprise'

/** A tenant's active license (null → free-tier defaults apply). */
export interface LicenseRead {
  tier: LicenseTier
  max_users: number
  max_agent_types: number
  monthly_agent_executions: number
  /** Effective built-in identity limit (legacy NULL is resolved server-side). */
  max_builtin_agent_identities?: number | null
  assigned_at: string | null
}

/** Tier + effective limits + current usage for one tenant. */
export interface TenantUsageRead {
  tier: LicenseTier
  max_users: number
  max_agent_types: number
  monthly_agent_executions: number
  /** Effective built-in identity limit (free tier 5; licensed value else 0). */
  max_builtin_agent_identities: number
  users: number
  agent_types: number
  executions_this_month: number
  /** Live count of the tenant's built-in identities (all statuses). */
  builtin_agent_identities: number
}

/** One quota dimension the backend can refuse on. */
export type QuotaType =
  | 'users'
  | 'agent_types'
  | 'monthly_executions'
  | 'builtin_agent_identities'

/** Structured quota refusal payload (backend quota_exhausted contract). */
export interface QuotaBlockedPayload {
  code: 'quota_exhausted'
  quota_type: QuotaType
  tier: LicenseTier
  limit: number
  used: number
  upgrade_path: string
}

export interface AuthState {
  isAuthenticated: boolean
  isLoading: boolean
  token: string | null
  claims: AuthClaims | null
}

// ── Log Viewer ─────────────────────────────────────────────────────────────────

export interface ExecutionLogEntry {
  id: string
  session_id?: string
  timestamp: string
  event_type: string
  log_level: string
  event_category?: 'functional' | 'guardrail' | 'posture' | 'termination' | 'validation'
  correlation_id?: string | null
  actor_type?: 'system' | 'user' | 'operator'
  message: string
  data: Record<string, unknown>
}

export type WorkingStepIconType = 'llm' | 'tool' | 'success' | 'error' | 'info' | 'delegating' | 'waiting'

export interface WorkingStepDetail {
  label: string
  content: string
  eventType?: string
}

export interface WorkingStep {
  id: string
  iconType: WorkingStepIconType
  message: string
  timestamp: string
  detail: WorkingStepDetail | null
}

export interface WorkingStepSpan {
  id: string
  title: string
  iconType: WorkingStepIconType
  children: (WorkingStep | WorkingStepSpan)[]
  collapsed: boolean
}

export interface LogSummary {
  identity: string | null
  role: string | null
  model: string | null
  inputType: AgentInputType | null
  sopsSkills: string[]
  planCompleted: number
  planTotal: number
  resultStatus: 'success' | 'failure' | 'terminated' | 'running' | 'unknown'
  startedAt: string | null
  completedAt: string | null
  durationMs: number | null
  guardrailUsage: GuardrailUsage | null
}

export interface StructuredLog {
  summary: LogSummary
  spans: WorkingStepSpan[]
  workingSteps: WorkingStep[]
  rawLog: string
}

export interface LogPresenterOptions {
  /** Actual session status from AgentJob — overrides inferred status from logs */
  sessionStatus?: AgentJobStatus
}

// ── Intervene ─────────────────────────────────────────────────────────────────

export type InterveneRequestStatus = 'pending' | 'responded' | 'cancelled' | 'expired'
export type InterventionType = 'approval' | 'choice' | 'text'

export interface InterveneRequest {
  id: string
  agent_session_id: string | null
  agent_type_id: string
  conversation_session_id?: string | null
  intervention_type: InterventionType
  reason: string
  choices?: string[]
  status: InterveneRequestStatus
  delegation_depth: number
  created_at: string
  responded_at?: string
  expires_at?: string
  response?: InterveneResponse
  agent_name?: string
  triggered_by_user_name?: string
  /** Present only for an optimization live-test approval (single use). */
  live_test?: LiveTestApprovalSummary | null
}

export interface InterveneResponse {
  id: string
  request_id: string
  operator_user_id: string
  approval_value?: boolean
  selected_choice?: string
  text_value?: string
  responded_at: string
  operator_user_name?: string
}

export interface InterveneMetrics {
  pending_count: number
  avg_response_time_seconds: number
  resolution_rate: number
}

// ── Intervention WebSocket Messages ─────────────────────────────────────────────

export interface InterveneRequestMessage {
  type: 'intervene_request'
  request_id: string
  intervention_type: InterventionType
  reason: string
  choices?: string[]
  agent_type?: string
  delegation_depth: number
  conversation_session_id: string
  /** Answerable-window deadline (ISO). The card expires proactively at this instant. */
  expires_at?: string | null
  /** Optimization live-test approval (exact operation list + expiry). */
  live_test?: LiveTestApprovalSummary | null
}

export interface InterveneResponseMessage {
  type: 'intervene_response'
  request_id: string
  approval_value?: boolean
  selected_choice?: string
  text_value?: string
}

export interface InterveneCancelMessage {
  type: 'intervene_cancel'
  request_id: string
}

export interface InterveneStatusMessage {
  type: 'intervene_status'
  request_id: string
  status: 'pending' | 'responded' | 'cancelled' | 'expired' | 'error'
  message?: string
}

export interface ChatBlockedMessage {
  type: 'chat_blocked'
  /** `intervention_pending` or the optimization `decision_pending`. */
  reason: string
  message: string
  intervene_request_id?: string
  live_test_request_id?: string
  expires_at?: string
}

export type InterventionWsMessage =
  | InterveneRequestMessage
  | InterveneStatusMessage
  | ChatBlockedMessage

// ── Conversational optimizer (optimization mode) ───────────────────────────────
//
// Optimization is a MODE of the subject agent type: the conversation's
// `agent_type_id` is the agent being optimized and runs with that agent's own
// identity, role and tool grants. These payloads mirror the Control Center
// `app/schemas/optimizer.py` contract — no path accepts a second agent type.

/** Where the optimizer model came from: explicit workspace choice or inherit. */
export type OptimizerModelSource = 'optimizer' | 'authoring'

/** One selectable optimizer model from this workspace's enabled catalogue. */
export interface OptimizerModelOption {
  model_id: string
  config_id: string
  config_display_name: string
  provider_type: ModelProviderType
}

/**
 * Workspace optimizer-model configuration (`GET/PUT
 * /agents/model-configs/optimizer-model`). `selected_model_id` echoes the RAW
 * stored value (a stale id stays visible so the UI asks for a re-select);
 * `effective_model_id` / `source` describe what optimization would really use.
 */
export interface OptimizerModelConfig {
  selected_model_id: string | null
  effective_model_id: string | null
  source: OptimizerModelSource | null
  configured: boolean
  enabled: boolean
  reason_code: string | null
  options: OptimizerModelOption[]
}

export interface OptimizerModelConfigUpdate {
  /** `null` clears the selection → inherit the plan-authoring model. */
  model_id: string | null
}

/** Optimizer-model projection carried inside an availability payload. */
export interface OptimizerModelState {
  model_id: string | null
  effective_model_id: string | null
  source: OptimizerModelSource | null
  configured: boolean
  enabled: boolean
  reason_code: string | null
}

/** The conversation's subject — always the session's own `agent_type_id`. */
export interface OptimizationSubject {
  agent_type_id: string
  name: string
  input_type: string
  is_conversational: boolean
}

/**
 * Computed (never stored) availability. Opening the conversation always
 * succeeds; `available` answers "may optimization WORK start now?". A missing
 * optimized plan is informational (`plan_present`), never a block.
 */
export interface OptimizationAvailability {
  available: boolean
  reason_code: string | null
  reason: string | null
  can_start_work: boolean
  plan_present: boolean
  optimized_plan_status: string | null
  successful_executions: number
  optimizer_model: OptimizerModelState
}

/** Replay-vs-live audit projection for an optimization conversation. */
export interface OptimizationAudit {
  replay_verifications: number
  live_operations: number
  last_live_at: string | null
  replay_only: boolean
}

/** `POST /conversations/optimization` response (conversation + subject + availability). */
export interface OptimizationConversation {
  conversation: ConversationSession
  subject: OptimizationSubject
  availability: OptimizationAvailability
}

/** `GET /conversations/{id}/optimization` (adds the audit projection). */
export interface OptimizationConversationDetail extends OptimizationConversation {
  audit: OptimizationAudit
}

/** Ledger state machine of one live-test request. */
export type LiveTestStatus =
  | 'pending'
  | 'approved'
  | 'executed'
  | 'failed'
  | 'denied'
  | 'expired'
  | 'cancelled'

/**
 * UI-only state of the approval card. `running` exists between an approval and
 * its result chunk — the ledger never stores it.
 */
export type LiveTestCardState =
  | 'pending'
  | 'running'
  | 'executed'
  | 'failed'
  | 'denied'
  | 'expired'
  | 'cancelled'

/**
 * One entry of the tool-call PREVIEW of the script that will run (never
 * secrets). Derived server-side from the script's own `tools.call(...)` lines —
 * it is evidence for the card, NOT the unit of approval (the whole script is).
 */
export interface LiveTestOperation {
  tool_name: string
  arguments: Record<string, unknown>
  purpose?: string | null
}

/** One `tools.call(...)` outcome inside a script run record. */
export interface ScriptRunToolCall {
  tool_name: string
  status: 'success' | 'error' | string
  duration_ms?: number | null
  result_summary?: string | null
  error?: string | null
}

/**
 * The single run record of an approved live test (`executed_operations[0]`).
 *
 * A live test runs the SCRIPT end-to-end once under the subject's own identity;
 * MCP tools are assumed to work. The record carries the script-level result plus
 * telemetry and the per-`tools.call` outcomes — never per-operation approvals.
 */
export interface ScriptRunRecord {
  kind: 'script_run' | string
  script_version_id: string | null
  script_name: string | null
  script_version_label: string | null
  status: 'success' | 'validation_failure' | 'fell_back' | 'partial_failure' | 'error' | string
  result_summary: string | null
  error: string | null
  duration_ms: number | null
  tool_calls: ScriptRunToolCall[]
  telemetry: Record<string, unknown>
}

/**
 * Live-test approval attached to an `intervene_request` / pending-intervention
 * read. Present only when the intervention is a live-test decision point; a
 * plain ask/decide request never carries it.
 */
export interface LiveTestApprovalSummary {
  live_test_request_id: string
  status: LiveTestStatus
  expires_at?: string | null
  /** The approved script version — the unit of approval. */
  script_version_id?: string | null
  script_name?: string | null
  script_version_label?: string | null
  /** Informational preview of the tools the script will call. */
  operations: LiveTestOperation[]
  /** The script run record (one entry) once executed/failed. */
  executed_operations?: ScriptRunRecord[] | null
  target_agent_type_id?: string | null
}

/** Decision attribution read from the linked intervention response. */
export interface LiveTestDecision {
  approval_value: boolean | null
  operator_user_id: string | null
  responded_at: string | null
}

/** One ledger row (`GET /conversations/{id}/live-test-requests`). */
export interface LiveTestRequest {
  id: string
  status: LiveTestStatus
  target_agent_type_id: string
  script_version_id: string | null
  script_name: string | null
  script_version_label: string | null
  requested_operations: LiveTestOperation[]
  executed_operations: ScriptRunRecord[] | null
  expires_at: string | null
  execution_started_at: string | null
  execution_finished_at: string | null
  decision: LiveTestDecision | null
  created_at: string | null
}

/**
 * `live_test_result` server chunk — emitted after an approved live test runs,
 * before the resumed reply, so the pending card can be replaced with the script
 * run record.
 */
export interface LiveTestResultMessage {
  type: 'live_test_result'
  live_test_request_id: string
  live_test_status: 'executed' | 'failed'
  script_version_id?: string | null
  /** The script run record (server also mirrors it into `executed_operations`). */
  script_run?: ScriptRunRecord | null
  executed_operations: ScriptRunRecord[]
  live_test_error?: string | null
}

// ── Agent Management Panel ─────────────────────────────────────────────────────

/** The seven equipment slots of the Agent Management Panel. */
export type AgentEquipmentSlotId =
  | 'role'
  | 'identity'
  | 'skills'
  | 'sops'
  | 'input_data_type'
  | 'output_data_type'
  | 'model'

/** Behaviour guardrails of an agent, drafted alongside the equipment slots. */
export interface AgentDraftGuardrails {
  maxIterations: number
  maxDelegationDepth: number
  maxDelegatedSteps: number
  executionTimeoutSeconds: number
  /** Raw token budget (k-value × 1000), null when unset. */
  tokenBudget: number | null
  tokenEnforcementMode: 'observe' | 'enforce'
  tokenFallbackMode: 'observe_and_log' | 'stop_on_next_hard_guardrail'
  conversationalTokenVisibilityMode: 'enabled' | 'disabled'
  conversationalContinuationPolicy: 'allow'
}

/**
 * Client-side in-memory draft of an agent: base properties (name, description,
 * system instruction, guardrails) plus equipment. Mutating the draft never
 * calls the API; Save maps it onto the agent-type update payload (one PUT).
 */
export interface AgentDraftComposition {
  /** Slug-style agent name (required, /^[a-z0-9-]+$/). */
  name: string
  description: string | null
  systemInstruction: string | null
  guardrails: AgentDraftGuardrails
  identityId: string | null
  roleId: string | null
  /** Skills attached to the agent, with binding order (mirrors skill_bindings). */
  skillBindings: SkillBindingInput[]
  /** SOPs attached to the agent, with binding order (mirrors sop_bindings). */
  sopBindings: SopBindingInput[]
  inputType: AgentInputType
  /** Input contract data type id (typed input only; null = free prompt). */
  inputDataTypeId: string | null
  /** Legacy free-text input schema (read-only display; never rewritten). */
  inputSchema: Record<string, unknown> | null
  /** Declared result type (explicit; legacy `auto` adapted to text/markdown). */
  outputType: AgentOutputType
  outputSchema: Record<string, unknown> | null
  outputDataTypeId: string | null
  /** True when the stored result type is the legacy `auto` value. */
  legacyAuto: boolean
  modelId: string | null
}

/** Result handed back by an inline create dialog for create-and-assign. */
export interface CreateAndAssignResult {
  id: string
  label: string
  /** For a created model config: its enabled model ids (model slot auto-assign). */
  enabledModelIds?: string[]
}

/** Which shared dialog the panel's SharedDialogHost should mount, if any. */
export type PanelDialogRequest =
  | { kind: 'agent_create' }
  | { kind: 'role' }
  | { kind: 'identity' }
  | { kind: 'skill' }
  | { kind: 'sop' }
  | { kind: 'input_data_type' }
  | { kind: 'output_data_type' }
  | { kind: 'model_config' }

/** Definition of one equipment slot (id, gating resource type, i18n keys, capabilities). */
export interface EquipmentSlotDefinition {
  id: AgentEquipmentSlotId
  /** Existing manifest resource type gating the slot's actions (read degradation). */
  resourceType: string
  labelKey: string
  hintKey: string
  /** Slots that hold multiple values (skills, SOPs). */
  multi: boolean
}

// ── API Integrations ────────────────────────────────────────────────────────────

export type ApiIntegrationStatus = McpServerStatus
export type ApiIntegrationKind = McpServerKind
export type ApiVersionStatus = 'draft' | 'active' | 'inactive'
export type ApiSpecSourceFormat = 'json' | 'yaml'
export type ApiSpecParseStatus = 'valid' | 'valid_with_warnings' | 'invalid'
export type HttpMethod = 'get' | 'post' | 'put' | 'patch' | 'delete' | 'head' | 'options'
export type ApiOperationSyncStatus = 'pending' | 'active' | 'inactive'
export type ApiSessionAuthType = 'api_key' | 'bearer_token' | 'basic_auth' | 'none'
export type WizardStage = 'basic_info' | 'spec_import' | 'operations' | 'sessions' | 'review'

export interface ApiChangeSummary {
  added?: string[]
  removed?: string[]
  modified?: string[]
  changed_operation_keys?: string[]
  added_count?: number
  removed_count?: number
  modified_count?: number
  unchanged_count?: number
  total_changed?: number
  counts?: {
    added?: number
    removed?: number
    modified?: number
    unchanged?: number
  }
  [key: string]: unknown
}

export interface ApiOperation {
  id?: string
  /** Stable identity (operationId when present else normalized method + path). */
  operation_key: string
  operation_id?: string | null
  method: HttpMethod
  path: string
  summary?: string | null
  /** Spec-provided description. */
  api_description?: string | null
  /** Administrator override (wins as the effective description when non-empty). */
  curated_description?: string | null
  /** Derived effective description when provided by the API. */
  effective_description?: string | null
  input_schema?: Record<string, unknown> | null
  response_schema?: Record<string, unknown> | null
  tool_name: string
  is_selected: boolean
  sync_status?: ApiOperationSyncStatus
  availability?: string
  is_available?: boolean
  version_id?: string
  editable?: boolean
  skill_binding_count?: number
  created_at?: string
  updated_at?: string
}

export interface ApiIntegrationVersionSummary {
  id: string
  integration_id?: string
  version_number: number
  status: ApiVersionStatus
  source_format?: ApiSpecSourceFormat
  spec_title?: string | null
  spec_version?: string | null
  base_url?: string | null
  source_url?: string | null
  parse_status?: ApiSpecParseStatus
  parse_errors?: Array<string | Record<string, unknown>>
  warnings?: Array<string | Record<string, unknown>>
  content_hash?: string | null
  base_version_id?: string | null
  change_summary?: ApiChangeSummary | null
  created_by_id?: string | null
  created_by_name?: string | null
  created_at?: string | null
  activated_by_id?: string | null
  activated_by_name?: string | null
  activated_at?: string | null
  operation_count?: number
  total_operations?: number
  catalogue_count?: number
  exposed_count?: number
  exposed_operations?: number
  editable?: boolean
  is_active?: boolean
  operations?: ApiOperation[]
}

export interface ApiIntegrationVersion extends ApiIntegrationVersionSummary {
  operations?: ApiOperation[]
  source_document?: Record<string, unknown> | null
  content_hash?: string
}

export interface ApiIntegrationVersionDetail extends ApiIntegrationVersion {
  operations: ApiOperation[]
  editable: boolean
}

export interface ApiIntegrationSummary {
  id: string
  name: string
  slug: string
  description?: string | null
  kind?: ApiIntegrationKind
  status: ApiIntegrationStatus
  base_url?: string | null
  active_version_id?: string | null
  active_version_number?: number | null
  active_version?: ApiIntegrationVersionSummary | null
  latest_version?: ApiIntegrationVersionSummary | null
  version_count?: number
  catalogue_count?: number
  operation_count?: number
  total_operations?: number
  exposed_count?: number
  exposed_operation_count?: number
  exposed_tool_count?: number
  session_count?: number
  wizard_stage?: WizardStage | string | null
  created_at?: string
  updated_at?: string
  last_updated?: string
  last_updated_at?: string | null
}

export interface ApiIntegrationDetail extends ApiIntegrationSummary {
  versions?: ApiIntegrationVersionSummary[]
  /** Backend detail name for the display version's catalogue. */
  catalogue?: ApiOperation[]
  catalogue_version_id?: string | null
  operations?: ApiOperation[]
  sessions?: ApiSession[]
  editable_version?: ApiIntegrationVersionSummary | null
}

export interface ApiIntegrationCreatePayload {
  name: string
  slug: string
  description?: string | null
}

export interface ApiIntegrationUpdatePayload {
  name?: string
  slug?: string
  description?: string | null
}

export interface ApiSpecDocumentPayload {
  content: string
  format?: ApiSpecSourceFormat
  source_url?: string
}

export interface ApiSpecFetchResult {
  content: string
  source_url: string
  source_format: ApiSpecSourceFormat
}

export interface ApiInitialSpecImportResult {
  integration_id?: string
  version?: ApiIntegrationVersionSummary | null
  created_version?: ApiIntegrationVersionSummary | null
  catalogue?: ApiOperation[]
  operations?: ApiOperation[]
  warnings?: Array<string | Record<string, unknown>>
  errors?: Array<string | Record<string, unknown>>
  parse_status?: ApiSpecParseStatus
  catalogue_count?: number
  exposed_count?: number
  spec_title?: string | null
  spec_version?: string | null
  base_url?: string | null
}

export interface ApiChangedOperation {
  operation_key: string
  change_type?: 'added' | 'removed' | 'modified'
  operation_id?: string | null
  method: HttpMethod
  path: string
  summary?: string | null
  tool_name?: string | null
  changed_facts?: string[]
  changed_fields?: string[]
  facts?: string[]
  changes?: string[]
  operation?: ApiOperation | null
  current_operation?: ApiOperation | null
}

export interface ApiVersionCompareResult {
  added?: ApiChangedOperation[]
  removed?: ApiChangedOperation[]
  modified?: ApiChangedOperation[]
  changed_operations?: ApiChangedOperation[]
  counts?: {
    added?: number
    removed?: number
    modified?: number
    unchanged?: number
    changed?: number
    total_candidate?: number
    total_base?: number
  }
  candidate_operations?: ApiOperation[]
  candidate_catalogue?: { operations?: ApiOperation[] } | ApiOperation[]
  catalogue?: ApiOperation[]
  candidate?: {
    source_format?: ApiSpecSourceFormat
    spec_title?: string | null
    spec_version?: string | null
    base_url?: string | null
    content_hash?: string
    parse_status?: ApiSpecParseStatus
    warnings?: Array<string | Record<string, unknown>>
    operations?: ApiOperation[]
  }
  candidate_spec?: Partial<ApiIntegrationVersionSummary>
  base_version_id?: string | null
  base_version_number?: number | null
  warnings?: Array<string | Record<string, unknown>>
  total_changed?: number
}

export interface ApiVersionOperationUpdateItem {
  operation_key: string
  operation_id?: string | null
  is_selected?: boolean
  curated_description?: string | null
}

export interface ApiVersionOperationsUpdateRequest {
  operations: ApiVersionOperationUpdateItem[]
}

export interface ApiVersionOperationsResult {
  exposed_count?: number
  total_count?: number
  operation_count?: number
  catalogue_count?: number
  operations?: ApiOperation[]
  availability?: string
}

export interface ApiVersionSaveRequest {
  content?: string
  source_url?: string
  format?: ApiSpecSourceFormat
  operations?: ApiVersionOperationUpdateItem[]
  curation?: ApiVersionOperationUpdateItem[]
}

export interface ApiVersionSaveResponse {
  changed?: boolean
  created?: boolean
  no_changes?: boolean
  version?: ApiIntegrationVersionSummary | null
  created_version?: ApiIntegrationVersionSummary | null
  change_summary?: ApiChangeSummary | null
  message?: string | null
}

export interface ApiVersionActivationResponse {
  integration_id?: string
  active_version_id?: string | null
  active_version_number?: number | null
  activated_version?: ApiIntegrationVersionSummary | null
  previous_active_version_id?: string | null
  previous_active_version_number?: number | null
  version?: ApiIntegrationVersionSummary | null
  demoted_version?: ApiIntegrationVersionSummary | null
  integration_status?: ApiIntegrationStatus
  exposed_count?: number
  catalogue_count?: number
  tool_count?: number
  message?: string
}

export interface ApiActivationResponse {
  integration_id?: string
  status?: ApiIntegrationStatus
  active_version_id?: string | null
  active_version_number?: number | null
  active_version?: ApiIntegrationVersionSummary | null
  exposed_count?: number
  hidden_tool_count?: number
  message?: string
  errors?: string[] | Array<{ message?: string; detail?: string }>
  detail?: string
}

export interface ApiKeyCredentialConfig {
  carrier?: 'header' | 'query'
  header_name?: string
  query_param?: string
  /** Backend canonical keys (non-secret carrier metadata). */
  location?: 'header' | 'query' | 'cookie'
  name?: string
  in?: 'header' | 'query' | 'cookie'
  param_name?: string
  api_key_header?: string
  as_bearer?: boolean
  prefix?: string
  value_template?: string
  [key: string]: unknown
}

export interface ApiSession {
  id: string
  integration_id?: string
  server_id?: string
  name: string
  description?: string | null
  auth_type: ApiSessionAuthType | McpSessionAuthType
  is_active: boolean
  is_default: boolean
  credential_config?: ApiKeyCredentialConfig | null
  credential_requirement?: CredentialRequirement | null
  credentials_configured?: boolean
  has_credentials?: boolean
  usable_for_activation?: boolean
  is_configured?: boolean
  identity_subject?: string | null
  identity_binding?: Record<string, unknown> | null
  created_at?: string
  updated_at?: string
}

export interface ApiSessionCredentials {
  api_key?: string
  token?: string
  bearer_token?: string
  username?: string
  password?: string
}

export interface ApiSessionCreatePayload {
  name: string
  description?: string | null
  auth_type: ApiSessionAuthType
  is_active?: boolean
  is_default?: boolean
  credential_config?: ApiKeyCredentialConfig | null
  credentials?: ApiSessionCredentials | null
}

export interface ApiSessionUpdatePayload {
  name?: string
  description?: string | null
  auth_type?: ApiSessionAuthType
  is_active?: boolean
  is_default?: boolean
  credential_config?: ApiKeyCredentialConfig | null
  credentials?: ApiSessionCredentials | null
}
