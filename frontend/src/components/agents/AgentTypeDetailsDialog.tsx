import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  IconButton,
  Link,
  List,
  ListItem,
  ListItemText,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  Tooltip,
  Typography,
} from '@mui/material'
import RefreshIcon from '@mui/icons-material/Refresh'
import CloseIcon from '@mui/icons-material/Close'
import EditIcon from '@mui/icons-material/Edit'
import OpenInNewIcon from '@mui/icons-material/OpenInNew'
import SettingsIcon from '@mui/icons-material/Settings'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAgentType, useAgentTypes } from '../../hooks/useAgentTypes'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import AgentPlanContent from './AgentPlanContent'
import { PanelTopologyCanvas } from './panel/PanelTopologyCanvas'
import { agentTypeToDraftComposition } from './agentTypeToDraftComposition'
import { COMMUNICATION_HUB_NODE_ID } from './topologyHub'
import { AgentJobLaunchDialog } from '../../pages/agents/AgentJobLaunchDialog'
import { AgentExecutionsDialog } from './AgentExecutionsDialog'
import { AgentExecutionDetailsDialog } from './AgentExecutionDetailsDialog'
import { ConversationSessionsTab } from './ConversationSessionsTab'
import { AgentOptimizedPlanTab } from './AgentOptimizedPlanTab'
import { AgentOptimizeAction } from './AgentOptimizeAction'
import { AgentClientsPanel } from './AgentClientsPanel'
import { ScriptViewDialog, type ScriptViewData } from './ScriptViewDialog'
import { ConversationDialog } from './ConversationDialog'
import { SopEditor } from './SopEditor'
import { SkillEditor } from './SkillEditor'
import { AgentRoleDialog } from './AgentRoleDialog'
import { AgentIdentityViewDialog } from './AgentIdentityViewDialog'
import apiClient from '../../api/apiClient'
import {
  localizeOptimizationGateReason,
  useOptimizationGate,
} from '../../hooks/useOptimizationGate'
import { extractPlanGenerationReason, type StructuredGateFailure } from '../../utils/errorUtils'
import type { AgentIdentity, AgentJob, AgentJobStatus, AgentRole, Skill, Sop, SopDetail, TopologyNode } from '../../types'

// ── Helpers ────────────────────────────────────────────────────────────────────

function statusColor(
  status: AgentJobStatus,
): 'default' | 'warning' | 'info' | 'success' | 'error' {
  if (status === 'queued') return 'default'
  if (status === 'running') return 'info'
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'error'
  return 'warning'
}

// ── Tab Panel ─────────────────────────────────────────────────────────────────

interface TabPanelProps {
  children?: React.ReactNode
  index: number
  value: number
}

function TabPanel({ children, value, index }: TabPanelProps) {
  return (
    <Box
      role="tabpanel"
      hidden={value !== index}
      id={`agent-details-tabpanel-${index}`}
      aria-labelledby={`agent-details-tab-${index}`}
      sx={{ pt: 2 }}
    >
      {value === index && children}
    </Box>
  )
}

// ── Props ──────────────────────────────────────────────────────────────────────

interface AgentTypeDetailsDialogProps {
  open: boolean
  agentTypeId: string | null
  onClose: () => void
  /** Which tab to select when the dialog opens. Defaults to 0 (Details). */
  initialTab?: number
}

// ── Component ─────────────────────────────────────────────────────────────────

/**
 * Dialog showing agent type details, plan preview, and execution logs.
 * Follows the Dialog Error Handling Standard from docs/config.yaml.
 */
export function AgentTypeDetailsDialog({
  open,
  agentTypeId,
  onClose,
  initialTab = 0,
}: AgentTypeDetailsDialogProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState(0)
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [launchOpen, setLaunchOpen] = useState(false)
  const [conversationDialogOpen, setConversationDialogOpen] = useState(false)
  const [roleViewOpen, setRoleViewOpen] = useState(false)
  const [identityViewOpen, setIdentityViewOpen] = useState(false)
  const [executionsDialogOpen, setExecutionsDialogOpen] = useState(false)
  const [executionDetailsDialogOpen, setExecutionDetailsDialogOpen] = useState(false)
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null)
  const [sopViewOpen, setSopViewOpen] = useState(false)
  const [sopViewSop, setSopViewSop] = useState<SopDetail | null>(null)
  const [skillViewOpen, setSkillViewOpen] = useState(false)
  const [skillViewSkill, setSkillViewSkill] = useState<Skill | null>(null)
  const [agentTypeViewOpen, setAgentTypeViewOpen] = useState(false)
  const [agentTypeViewId, setAgentTypeViewId] = useState<string | null>(null)
  const [viewScript, setViewScript] = useState<ScriptViewData | null>(null)
  const [planGenerationFailure, setPlanGenerationFailure] =
    useState<StructuredGateFailure | null>(null)
  const [isReloading, setIsReloading] = useState(false)

  // Reset tab and error when dialog opens
  useEffect(() => {
    if (open) {
      setActiveTab(initialTab)
      setDialogError(null)
      setPlanGenerationFailure(null)
    }
  }, [open, initialTab])

  const {
    data: agentType,
    isLoading,
    error: fetchError,
  } = useAgentType(agentTypeId ?? '')

  // Show fetch errors via dialogError pattern
  useEffect(() => {
    if (fetchError) {
      setDialogError(fetchError)
    }
  }, [fetchError])

  // Composed plan/optimize gate: conversational → authoring model → executions.
  // `can_generate_plan` gates the explicit Generate/Regenerate plan actions.
  const { data: planGate } = useOptimizationGate(agentTypeId, open)

  // Execution Logs tab query — keyed separately from the page-level cache
  const { data: dialogSessions, isLoading: sessionsLoading } = useQuery<AgentJob[]>({
    queryKey: ['agents', 'sessions', 'dialog', agentTypeId],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentJob[]>(
        `/agents/sessions?agent_type_id=${agentTypeId}&limit=10`,
      )
      return data
    },
    enabled: !!agentTypeId && open && activeTab === 3,
  })

  // Role/identity name resolution — fetches all roles/identities (uses cached React Query data)
  const { data: allRoles } = useQuery<AgentRole[]>({
    queryKey: ['agents', 'roles'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentRole[]>('/agents/roles')
      return data
    },
    enabled: open && !!agentType?.role_id,
  })

  const { data: allIdentities } = useQuery<AgentIdentity[]>({
    queryKey: ['agents', 'identities'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentIdentity[]>('/agents/identities')
      return data
    },
    enabled: open && !!agentType?.identity_id,
  })

  // Agent Topology: SOPs and Skills — only fetched for conversation agents on tab 1
  const isConversation = agentType?.input_type === 'conversation'

  // All agent types — for resolving delegation target names in preview/topology
  const { data: allAgentTypes } = useAgentTypes()

  const { data: allSops } = useQuery<Sop[]>({
    queryKey: ['sops'],
    queryFn: async () => {
      const { data } = await apiClient.get<Sop[]>('/sops')
      return data
    },
    enabled: open && activeTab === 1,
  })

  const { data: allSkills } = useQuery<Skill[]>({
    queryKey: ['skills'],
    queryFn: async () => {
      const { data } = await apiClient.get<Skill[]>('/skills')
      return data
    },
    enabled: open && activeTab === 1,
  })

  // Fetch SOP details (with steps) to derive SOP→Skill relationships
  const currentRole = allRoles?.find((r) => r.id === agentType?.role_id)
  const roleSopIds = (allSops ?? [])
    .filter((s) => currentRole?.sop_ids.includes(s.id))
    .map((s) => s.id)

  const { data: sopDetails } = useQuery<SopDetail[]>({
    queryKey: ['sops', 'details', roleSopIds],
    queryFn: async () => {
      const results = await Promise.all(
        roleSopIds.map((id) => apiClient.get<SopDetail>(`/sops/${id}`).then((r) => r.data)),
      )
      return results
    },
    enabled: open && isConversation && activeTab === 1 && roleSopIds.length > 0,
  })

  const roleSops = (allSops ?? []).filter((s) => currentRole?.sop_ids.includes(s.id))
  const roleSkills = (allSkills ?? []).filter((s) => currentRole?.skill_ids.includes(s.id))

  // When binding lists exist, filter to only show bound SOPs and skills
  const hasBindings = (agentType?.sop_bindings && agentType.sop_bindings.length > 0) ||
    (agentType?.skill_bindings && agentType.skill_bindings.length > 0)
  const boundSopIds = new Set((agentType?.sop_bindings ?? []).map((b) => b.sop_id))
  const boundSkillIds = new Set((agentType?.skill_bindings ?? []).map((b) => b.skill_id))
  const displaySops = hasBindings ? roleSops.filter((s) => boundSopIds.has(s.id)) : roleSops
  const displaySkills = hasBindings ? roleSkills.filter((s) => boundSkillIds.has(s.id)) : roleSkills

  const planGeneratedAt = useMemo(
    () =>
      agentType?.plan?.generated_at
        ? new Date(agentType.plan.generated_at)
        : null,
    [agentType?.plan?.generated_at],
  )

  const latestPreviewDefinitionUpdate = useMemo(() => {
    const timestamps = [
      currentRole?.updated_at,
      ...roleSops.map((sop) => sop.updated_at),
      ...roleSkills.map((skill) => skill.updated_at),
    ]
      .filter((value): value is string => !!value)
      .map((value) => new Date(value).getTime())
      .filter((value) => !Number.isNaN(value))

    if (timestamps.length === 0) {
      return null
    }

    return new Date(Math.max(...timestamps))
  }, [currentRole?.updated_at, roleSops, roleSkills])

  // Server-authoritative staleness (any impacting change after generation:
  // instructions, SOP content, skill content, data types incl. children).
  // The client-side definition-date heuristic is kept as a fallback for
  // cached agent-type payloads that predate the server flag.
  const serverPlanStale = agentType?.plan_stale === true
  const planIsStale = serverPlanStale || (!!planGeneratedAt && !!latestPreviewDefinitionUpdate && latestPreviewDefinitionUpdate > planGeneratedAt)

  // Plan generation is explicit-only and gated on the workspace authoring model
  // (and never exists for conversational agents). A partial/legacy gate payload
  // fails open — the backend re-checks and returns the structured 412.
  const isConversationalAgent = isConversation === true || planGate?.is_conversational === true
  const planHasSteps = (agentType?.plan?.plan_steps?.length ?? 0) > 0
  const planGenerationFailed = agentType?.plan?.generation_status === 'failed'
  const planIsEmpty = !agentType?.plan || (planGenerationFailed && !planHasSteps)
  // ONE consolidated explanation instead of three overlapping warnings.
  const planNeedsAttention =
    !isConversationalAgent &&
    !planIsEmpty &&
    (planIsStale || planGenerationFailed || planGenerationFailure !== null)
  const planAttentionReason = planGenerationFailure
    ? (localizeOptimizationGateReason(
        t,
        planGenerationFailure.reason_code,
        planGenerationFailure.reason,
      ) ?? t('agents.plan.generationFailedFallback'))
    : (agentType?.plan?.generation_error ?? null)
  const planGateKnown = typeof planGate?.can_generate_plan === 'boolean'
  const canGeneratePlan = planGateKnown ? planGate?.can_generate_plan === true : true
  const planBlockedReason =
    !isConversationalAgent && planGateKnown && !canGeneratePlan
      ? localizeOptimizationGateReason(t, planGate?.reason_code, planGate?.reason)
      : null

  const regeneratePlanMutation = useMutation({
    mutationFn: async () => {
      if (!agentTypeId) {
        throw new Error('Agent type not selected')
      }
      // Plan authoring the full composition routinely takes 2-3 minutes — the
      // default 30s client timeout is far too short. Keep this in sync with
      // ``PLAN_GENERATION_TIMEOUT_SECONDS`` (240s) on the backend.
      const { data } = await apiClient.post(
        `/agents/types/${agentTypeId}/regenerate-plan`,
        undefined,
        { timeout: 240_000 },
      )
      return data
    },
    onSuccess: async () => {
      // The plan renders without a reload: refresh the agent type (+ gate),
      // the type list, scripts compiled from the old plan, and the optimized-plan
      // tab state.
      await queryClient.invalidateQueries({ queryKey: ['agents', 'types', agentTypeId] })
      await queryClient.invalidateQueries({ queryKey: ['agents', 'types'] })
      await queryClient.invalidateQueries({ queryKey: ['scripts'] })
      await queryClient.invalidateQueries({
        queryKey: ['agents', 'types', agentTypeId, 'optimized-plan'],
      })
    },
    onError: (error) => {
      // A blocked generation keeps the last good plan visible and explains why.
      const failure = extractPlanGenerationReason(error)
      if (failure) {
        setPlanGenerationFailure(failure)
      } else {
        setDialogError(error)
      }
    },
  })

  const handleGeneratePlan = () => {
    if (!canGeneratePlan || isConversationalAgent) return
    setDialogError(null)
    setPlanGenerationFailure(null)
    regeneratePlanMutation.mutate()
  }

  // Show a processing spinner in the Implementation Plan tab while the
  // authoring call is in flight (or a server-side pending plan is being written).
  const isPlanGenerating =
    regeneratePlanMutation.isPending ||
    (!isConversationalAgent && agentType?.plan?.generation_status === 'pending')

  const roleName = agentType?.role_id
    ? (allRoles?.find((r) => r.id === agentType.role_id)?.name ?? agentType.role_id)
    : null

  const identityName = agentType?.identity_id
    ? (allIdentities?.find((i) => i.id === agentType.identity_id)?.name ?? agentType.identity_id)
    : null

  // Map the loaded agent type into the draft-composition shape consumed by
  // the canonical panel topology canvas (pure, derived, read-only).
  const draftComposition = useMemo(
    () => (agentType ? agentTypeToDraftComposition(agentType) : null),
    [agentType],
  )

  /**
   * Manual reload for the whole dialog: re-reads the agent type (base/optimized
   * plan state, tool grants, instances), its execution sessions, the Optimize
   * gate and any scripts shown in the tabs. Use it when a background run
   * (e.g. an optimization command) changed state while the dialog was open.
   */
  const handleReloadDialog = async () => {
    if (!agentTypeId || isReloading) return
    setIsReloading(true)
    setDialogError(null)
    try {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['agents', 'types', agentTypeId] }),
        queryClient.invalidateQueries({ queryKey: ['agents', 'types'] }),
        queryClient.invalidateQueries({ queryKey: ['agents', 'sessions'] }),
        queryClient.invalidateQueries({ queryKey: ['scripts'] }),
        queryClient.invalidateQueries({ queryKey: ['sops'] }),
        queryClient.invalidateQueries({ queryKey: ['skills'] }),
        queryClient.invalidateQueries({ queryKey: ['agents', 'roles'] }),
        queryClient.invalidateQueries({ queryKey: ['agents', 'identities'] }),
      ])
    } finally {
      setIsReloading(false)
    }
  }

  const handleClose = () => {
    setDialogError(null)
    setPlanGenerationFailure(null)
    onClose()
  }

  const handleEdit = () => {
    // Defense in depth: system agent types are backend-protected — never
    // navigate to the edit form for them.
    if (agentType?.is_system) return
    if (agentType) {
      // Navigate to agents page with state to open edit dialog
      navigate('/agents', { 
        state: { 
          editAgentType: agentType
        } 
      })
      onClose()
    }
  }

  const handleNodeClick = useCallback((node: TopologyNode) => {
    // Communication Hub is a static platform node — clicking it is a safe
    // no-op (never misparse its id as an entity reference).
    if (node.id === COMMUNICATION_HUB_NODE_ID || node.type === 'communication_hub') {
      return
    }
    // Empty-slot placeholders carry no entity reference.
    if (node.id === 'sop_empty' || node.id === 'tool_empty' || node.usage === 'empty') {
      return
    }
    const colonIdx = node.id.indexOf(':')
    const type = colonIdx >= 0 ? node.id.slice(0, colonIdx) : node.type
    // Panel-canvas node ids use the `type_id` prefix form (e.g. `sop_x`);
    // strip it to resolve the entity id. Colon-form ids (`type:id`) slice.
    let entityId = colonIdx >= 0 ? node.id.slice(colonIdx + 1) : node.id
    if (colonIdx < 0) {
      const prefixed = /^(?:sop|skill|tool|agent_type)_(.+)$/.exec(entityId)
      if (prefixed) entityId = prefixed[1]
    }

    if (type === 'role') {
      setRoleViewOpen(true)
      return
    }
    if (type === 'identity') {
      setIdentityViewOpen(true)
      return
    }
    if (type === 'agent') {
      return
    }
    if (type === 'sop') {
      const detail = (sopDetails ?? []).find((d) => d.id === entityId)
      if (detail) {
        setSopViewSop(detail)
        setSopViewOpen(true)
      } else {
        apiClient.get<SopDetail>(`/sops/${entityId}`).then(({ data }) => {
          setSopViewSop(data)
          setSopViewOpen(true)
        })
      }
      return
    }
    if (type === 'skill') {
      apiClient.get<Skill>(`/skills/${entityId}`).then(({ data }) => {
        setSkillViewSkill(data)
        setSkillViewOpen(true)
      })
      return
    }
    if (type === 'agent_type') {
      setAgentTypeViewId(entityId)
      setAgentTypeViewOpen(true)
    }
  }, [sopDetails])

  const handleViewAllExecutions = () => {
    setExecutionsDialogOpen(true)
  }

  return (
    <>
      <Dialog
        open={open}
        onClose={handleClose}
        maxWidth="xl"
        fullWidth
        PaperProps={{ sx: { width: { xs: '100%', sm: '90%', lg: '95%' } } }}
      >
        <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Typography variant="h6" component="span">
            {agentType ? agentType.name : t('agents.types.dialogTitle')}
          </Typography>
          <Box display="flex" alignItems="center" gap={1}>
            <Tooltip title={t('app.refresh', { defaultValue: 'Refresh' })}>
              <span>
                <IconButton
                  size="small"
                  onClick={() => void handleReloadDialog()}
                  disabled={isReloading || !agentTypeId}
                  aria-label={t('app.refresh', { defaultValue: 'Refresh' })}
                  data-testid="reload-agent-dialog"
                >
                  {isReloading ? <CircularProgress size={16} /> : <RefreshIcon />}
                </IconButton>
              </span>
            </Tooltip>
            {agentType && !agentType.is_system && (
              <Tooltip title={t('app.edit')}>
                <IconButton size="small" onClick={handleEdit} aria-label={t('app.edit')}>
                  <EditIcon />
                </IconButton>
              </Tooltip>
            )}
            {agentType?.is_system && (
              <Tooltip title={t('agents.types.systemProtected')}>
                {/* Disabled wrapper keeps the tooltip reachable while making
                    the edit action clearly unavailable for system agents. */}
                <span>
                  <IconButton size="small" disabled aria-label={t('agents.types.systemProtected')} data-testid="edit-agent-type-disabled">
                    <EditIcon />
                  </IconButton>
                </span>
              </Tooltip>
            )}
            <Tooltip title={t('app.close')}>
              <IconButton size="small" onClick={handleClose} aria-label={t('app.close')}>
                <CloseIcon />
              </IconButton>
            </Tooltip>
          </Box>
        </DialogTitle>

        <DialogContent dividers sx={{ p: 0 }}>
          {/* Error display — always first in DialogContent per project standard */}
          {dialogError != null && (
            <Box sx={{ p: 2, pb: 0 }}>
              <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
            </Box>
          )}

          {isLoading && !agentType && (
            <Box display="flex" justifyContent="center" p={4}>
              <CircularProgress />
            </Box>
          )}

          {agentType && (
            <>
              <Box sx={{ borderBottom: 1, borderColor: 'divider', px: 2 }}>
                <Tabs
                  value={activeTab}
                  onChange={(_, v: number) => setActiveTab(v)}
                  aria-label={t('agents.types.dialogTitle')}
                >
                  <Tab
                    label={t('agents.types.detailsTab')}
                    value={0}
                    id="agent-details-tab-0"
                    aria-controls="agent-details-tabpanel-0"
                  />
                  <Tab
                    label={t('agents.types.agentTopologyTab')}
                    value={1}
                    id="agent-details-tab-1"
                    aria-controls="agent-details-tabpanel-1"
                  />
                  <Tab
                    label={t('agents.types.implementationPlanTab')}
                    value={2}
                    id="agent-details-tab-2"
                    aria-controls="agent-details-tabpanel-2"
                  />
                  <Tab
                    label={t('agents.types.executionLogsTab')}
                    value={3}
                    id="agent-details-tab-3"
                    aria-controls="agent-details-tabpanel-3"
                  />
                  {agentType.input_type === 'conversation' && (
                    <Tab
                      label={t('conversations.sessions.tabLabel')}
                      value={4}
                      id="agent-details-tab-4"
                      aria-controls="agent-details-tabpanel-4"
                    />
                  )}
                  <Tab
                    label={t('agents.optimizedPlan.tab')}
                    value={5}
                    id="agent-details-tab-5"
                    aria-controls="agent-details-tabpanel-5"
                  />
                  <Tab
                    label={t('agents.types.clientsTab', 'Clients')}
                    value={6}
                    id="agent-details-tab-6"
                    aria-controls="agent-details-tabpanel-6"
                  />
                </Tabs>
              </Box>

              <Box sx={{ px: 2, pb: 2 }}>
                {/* ── Tab 0: Details ──────────────────────────────────────── */}
                <TabPanel value={activeTab} index={0}>
                  <Box display="flex" flexWrap="wrap" gap={2}>
                    <Box sx={{ flex: '1 1 30%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('app.name')}
                      </Typography>
                      <Typography variant="body2" fontWeight={500} mt={0.25}>
                        {agentType.name}
                      </Typography>
                    </Box>
                    <Box sx={{ flex: '1 1 30%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('app.status')}
                      </Typography>
                      <Box mt={0.25}>
                        <Chip
                          label={agentType.is_active ? t('app.active') : t('app.inactive')}
                          color={agentType.is_active ? 'success' : 'default'}
                          size="small"
                        />
                      </Box>
                    </Box>
                    <Box sx={{ flex: '1 1 30%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('agents.llmModel')}
                      </Typography>
                      <Typography variant="body2" mt={0.25}>
                        {agentType.model_id ?? '—'}
                      </Typography>
                    </Box>
                    <Box sx={{ flex: '1 1 40%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('agents.types.inputType')}
                      </Typography>
                      <Box mt={0.25} display="flex" gap={0.5} flexWrap="wrap">
                        <Chip
                          label={agentType.input_type === 'conversation'
                            ? t('agents.types.inputConversation')
                            : agentType.input_type === 'typed'
                              ? t('agents.types.inputTyped')
                              : agentType.input_type === 'text'
                                ? t('agents.types.inputText')
                                : t('agents.types.inputNone')}
                          size="small"
                          variant="outlined"
                        />
                        {agentType.input_data_type_name && (
                          <Chip label={agentType.input_data_type_name} size="small" variant="outlined" color="info" />
                        )}
                      </Box>
                    </Box>
                    <Box sx={{ flex: '1 1 40%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('agents.types.contract.resultType')}
                      </Typography>
                      <Box mt={0.25} display="flex" gap={0.5} flexWrap="wrap">
                        {/* Declared result type in the new vocabulary (task
                            5.14): legacy `auto` is never displayed raw — the
                            normalised type shows with a legacy marker. */}
                        <Chip
                          label={agentType.input_type === 'conversation'
                            ? t('agents.types.contract.conversationalFixedMarkdownShort', { defaultValue: 'Text — automatic' })
                            : (agentType.declared_result_type ?? agentType.output_type) === 'typed'
                              ? t('agents.types.contract.resultTyped', { defaultValue: 'Typed (data type)' })
                              : t('agents.types.contract.resultText', { defaultValue: 'Text' })}
                          size="small"
                          variant="outlined"
                        />
                        {agentType.legacy_auto && (
                          <Chip
                            data-testid="legacy-auto-chip"
                            label={t('agents.types.contract.legacyBadge', { defaultValue: 'Legacy auto' })}
                            size="small"
                            color="warning"
                            variant="outlined"
                          />
                        )}
                        {agentType.output_data_type_name && (
                          <Chip
                            label={agentType.output_data_type_name}
                            size="small"
                            variant="outlined"
                            color="info"
                          />
                        )}
                      </Box>
                    </Box>

                    {/* Role — clickable name opening AgentRoleViewDialog */}
                    <Box sx={{ flex: '1 1 40%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('agents.types.role')}
                      </Typography>
                      <Box mt={0.25}>
                        {roleName ? (
                          <Link
                            component="button"
                            variant="body2"
                            underline="hover"
                            sx={{ cursor: 'pointer', fontWeight: 500 }}
                            onClick={() => setRoleViewOpen(true)}
                          >
                            {roleName}
                          </Link>
                        ) : (
                          <Typography variant="body2" color="text.secondary">—</Typography>
                        )}
                      </Box>
                    </Box>

                    {/* Identity — clickable name opening AgentIdentityViewDialog */}
                    <Box sx={{ flex: '1 1 40%', minWidth: 140 }}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('agents.types.identity')}
                      </Typography>
                      <Box mt={0.25}>
                        {identityName ? (
                          <Link
                            component="button"
                            variant="body2"
                            underline="hover"
                            sx={{ cursor: 'pointer', fontWeight: 500 }}
                            onClick={() => setIdentityViewOpen(true)}
                          >
                            {identityName}
                          </Link>
                        ) : (
                          <Typography variant="body2" color="text.secondary">—</Typography>
                        )}
                      </Box>
                    </Box>
                  </Box>

                  {agentType.description && (
                    <Box mt={2}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('app.description')}
                      </Typography>
                      <Typography variant="body2" mt={0.25}>{agentType.description}</Typography>
                    </Box>
                  )}

                  {agentType.system_instruction && (
                    <Box mt={2}>
                      <Typography variant="caption" color="text.secondary" display="block">
                        {t('agents.types.systemPrompt')}
                      </Typography>
                      <Box
                        component="pre"
                        sx={{
                          mt: 0.5,
                          p: 1,
                          bgcolor: 'grey.100',
                          borderRadius: 1,
                          fontSize: 12,
                          whiteSpace: 'pre-wrap',
                          wordBreak: 'break-word',
                          maxHeight: 160,
                          overflow: 'auto',
                        }}
                      >
                        {agentType.system_instruction}
                      </Box>
                    </Box>
                  )}

                </TabPanel>

                {/* ── Tab 1: Agent Topology ─────────────────────────────── */}
                <TabPanel value={activeTab} index={1}>
                  {isConversation ? (
                    <Box>
                      {draftComposition && (
                        <PanelTopologyCanvas
                          agentName={agentType.name}
                          draft={draftComposition}
                          isDirty={false}
                          onNodeClick={handleNodeClick}
                        />
                      )}

                      <Divider sx={{ my: 2 }} />

                      <Typography variant="subtitle2" gutterBottom>
                        {t('agents.types.agentSops')}
                      </Typography>
                      {displaySops.length === 0 ? (
                        <Typography variant="body2" color="text.secondary" mb={2}>
                          {hasBindings ? t('agents.types.noSopsBound') : t('agents.types.noSopsAssigned')}
                        </Typography>
                      ) : (
                        <List dense disablePadding sx={{ mb: 2 }}>
                          {displaySops.map((sop) => (
                            <ListItem key={sop.id} disableGutters secondaryAction={
                              boundSopIds.has(sop.id) ? (
                                <Chip label={t('agents.types.bindings.bound')} size="small" color="primary" variant="outlined" />
                              ) : null
                            }>
                              <ListItemText
                                primary={sop.name}
                                secondary={sop.description ?? undefined}
                              />
                            </ListItem>
                          ))}
                        </List>
                      )}

                      {displaySops.length > 0 && (
                        <>
                          <Divider sx={{ my: 1.5 }} />
                          <Typography variant="subtitle2" gutterBottom>
                            {t('agents.plan.steps')}
                          </Typography>
                          <List dense disablePadding sx={{ mb: 2 }}>
                            {(sopDetails ?? []).flatMap((detail) =>
                              [...detail.steps]
                                .sort((a, b) => a.order - b.order)
                                .map((step) => {
                                  const delegatedName = step.step_type === 'agent_delegation' && step.target_agent_type_id
                                    ? ((allAgentTypes ?? []).find((at) => at.id === step.target_agent_type_id)?.name ?? step.target_agent_type_id)
                                    : null
                                  const stepLabel =
                                    step.step_type === 'agent_delegation'
                                      ? `${step.name ?? 'Agent delegation'} → ${delegatedName ?? 'unknown'}`
                                      : step.name ?? 'Skill invocation'
                                  return (
                                    <ListItem key={step.id} disableGutters>
                                      <ListItemText
                                        primary={stepLabel}
                                        secondary={t(`agents.plan.stepTypes.${step.step_type}`)}
                                      />
                                    </ListItem>
                                  )
                                }),
                            )}
                          </List>
                        </>
                      )}

                      <Divider sx={{ my: 1.5 }} />

                      <Typography variant="subtitle2" gutterBottom>
                        {t('agents.types.agentSkills')}
                      </Typography>
                      {displaySkills.length === 0 ? (
                        <Typography variant="body2" color="text.secondary">
                          {hasBindings ? t('agents.types.noSkillsBound') : t('agents.types.noSkillsAssigned')}
                        </Typography>
                      ) : (
                        <List dense disablePadding>
                          {displaySkills.map((skill) => (
                            <ListItem key={skill.id} disableGutters secondaryAction={
                              boundSkillIds.has(skill.id) ? (
                                <Chip label={t('agents.types.bindings.bound')} size="small" color="secondary" variant="outlined" />
                              ) : null
                            }>
                              <ListItemText
                                primary={skill.name}
                                secondary={skill.description ?? undefined}
                              />
                            </ListItem>
                          ))}
                        </List>
                      )}
                    </Box>
                  ) : (
                    <Box>
                      {draftComposition && (
                        <PanelTopologyCanvas
                          agentName={agentType.name}
                          draft={draftComposition}
                          isDirty={false}
                          onNodeClick={handleNodeClick}
                        />
                      )}
                    </Box>
                  )}
                </TabPanel>

                {/* ── Tab 2: Implementation Plan ───────────────────────── */}
                <TabPanel value={activeTab} index={2}>
                  {isConversationalAgent && (
                    <Alert
                      severity="info"
                      sx={{ mb: 2 }}
                      data-testid="plan-conversational-unavailable"
                    >
                      {t('agents.plan.conversationalUnavailable')}
                    </Alert>
                  )}

                  {!isConversationalAgent && planBlockedReason && (
                    <Alert
                      severity="warning"
                      sx={{ mb: 2 }}
                      data-testid="plan-generation-blocked"
                      action={
                        <Button
                          color="inherit"
                          size="small"
                          startIcon={<SettingsIcon />}
                          onClick={() => navigate('/system-config')}
                          data-testid="plan-system-config-shortcut"
                        >
                          {t('agents.plan.systemConfigShortcut')}
                        </Button>
                      }
                    >
                      <Typography variant="subtitle2" fontWeight={700}>
                        {t('agents.plan.blockedTitle')}
                      </Typography>
                      <Typography variant="body2">{planBlockedReason}</Typography>
                    </Alert>
                  )}

                  {planNeedsAttention && (
                    <Alert
                      severity="warning"
                      sx={{ mb: 2 }}
                      data-testid="plan-needs-attention"
                      action={
                        planGenerationFailure?.reason_code?.startsWith('authoring_model') ? (
                          <Button
                            color="inherit"
                            size="small"
                            onClick={() => navigate('/system-config')}
                            data-testid="plan-generation-failed-system-config"
                          >
                            {t('agents.plan.systemConfigShortcut')}
                          </Button>
                        ) : undefined
                      }
                    >
                      <Typography variant="subtitle2" fontWeight={700}>
                        {t('agents.plan.needsAttentionTitle')}
                      </Typography>
                      <Typography variant="body2">
                        {planIsStale
                          ? t('agents.plan.needsAttentionStale')
                          : t('agents.plan.needsAttentionFailed')}
                      </Typography>
                      {planAttentionReason && (
                        <Typography
                          variant="caption"
                          color="text.secondary"
                          display="block"
                          mt={0.5}
                        >
                          {planAttentionReason}
                        </Typography>
                      )}
                    </Alert>
                  )}

                  {!isConversationalAgent && !planIsEmpty && (
                    <Box
                      display="flex"
                      gap={1}
                      alignItems="center"
                      mb={1.5}
                      data-testid="plan-status-row"
                    >
                      <Typography variant="caption" color="text.secondary">
                        {t('agents.plan.statusLabel')}
                      </Typography>
                      <Chip
                        data-testid="plan-status-chip"
                        size="small"
                        color={planIsStale ? 'warning' : 'success'}
                        variant={planIsStale ? 'filled' : 'outlined'}
                        label={
                          planIsStale
                            ? t('agents.plan.statusOutdated')
                            : t('agents.plan.statusCurrent')
                        }
                      />
                    </Box>
                  )}

                  {!isConversationalAgent && !planIsEmpty && (
                    <Box display="flex" justifyContent="flex-end" gap={1} sx={{ mb: 2 }}>
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<RefreshIcon />}
                        onClick={() => {
                          void queryClient.invalidateQueries({ queryKey: ['agents', 'types'] })
                          void queryClient.invalidateQueries({
                            queryKey: ['agents', 'sessions', 'dialog', agentTypeId],
                          })
                          void queryClient.invalidateQueries({ queryKey: ['scripts'] })
                        }}
                      >
                        {t('app.refresh')}
                      </Button>
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<RefreshIcon />}
                        onClick={handleGeneratePlan}
                        disabled={!canGeneratePlan || regeneratePlanMutation.isPending}
                        data-testid="plan-regenerate"
                      >
                        {regeneratePlanMutation.isPending
                          ? t('agents.plan.generating')
                          : t('agents.plan.regenerate')}
                      </Button>
                    </Box>
                  )}

                  {!isConversationalAgent && (
                    <Box>
                      {isPlanGenerating ? (
                        <Box textAlign="center" py={4} data-testid="plan-generating">
                          <CircularProgress size={28} />
                          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                            {t('agents.plan.generating')}
                          </Typography>
                        </Box>
                      ) : planIsEmpty ? (
                        <Box textAlign="center" py={3} data-testid="plan-empty-state">
                          <Typography variant="subtitle1" fontWeight={600}>
                            {t('agents.plan.emptyTitle')}
                          </Typography>
                          <Typography
                            variant="body2"
                            color="text.secondary"
                            sx={{ mt: 0.5, mb: 2, maxWidth: 520, mx: 'auto' }}
                          >
                            {t('agents.plan.emptyHint')}
                          </Typography>
                          {planGenerationFailed && (
                            <Typography
                              variant="body2"
                              color="warning.dark"
                              sx={{ mt: -1, mb: 2, maxWidth: 520, mx: 'auto' }}
                            >
                              {t('agents.plan.needsAttentionFailed')}
                            </Typography>
                          )}
                          <Button
                            variant="contained"
                            startIcon={<RefreshIcon />}
                            onClick={handleGeneratePlan}
                            disabled={!canGeneratePlan || regeneratePlanMutation.isPending}
                            data-testid="plan-generate"
                          >
                            {regeneratePlanMutation.isPending
                              ? t('agents.plan.generating')
                              : t('agents.plan.generate')}
                          </Button>
                        </Box>
                      ) : (
                        <AgentPlanContent
                          plan={agentType.plan}
                          noPlanMessage={t('agents.types.noPlan')}
                          hideTopology
                          // Base-plan script links point to the Optimized Plan
                          // tab (index 5) where per-step script dialogs live.
                          onOpenScript={() => setActiveTab(5)}
                        />
                      )}
                    </Box>
                  )}
                </TabPanel>

                {/* ── Tab 3: Execution Logs ────────────────────────────────── */}
                <TabPanel value={activeTab} index={3}>
                  {sessionsLoading ? (
                    <Box display="flex" justifyContent="center" pt={2}>
                      <CircularProgress size={24} />
                    </Box>
                  ) : !dialogSessions || dialogSessions.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                      {t('agents.sessions.dashboardEmpty')}
                    </Typography>
                  ) : (
                    <TableContainer>
                      <Table size="small">
                        <TableHead>
                          <TableRow>
                            <TableCell>{t('agents.sessions.sessionId')}</TableCell>
                            <TableCell>{t('app.status')}</TableCell>
                            <TableCell>{t('agents.sessions.createdAt')}</TableCell>
                            <TableCell align="right">{t('app.actions')}</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {dialogSessions.map((session) => (
                            <TableRow key={session.id} hover>
                              <TableCell>
                                <Typography variant="body2" fontFamily="monospace" fontSize={12}>
                                  {session.id.slice(0, 8)}…
                                </Typography>
                              </TableCell>
                              <TableCell>
                                <Box display="flex" gap={0.5} alignItems="center" flexWrap="wrap">
                                  <Chip
                                    label={t(
                                      `agents.sessions.status${session.status.replace(/^./, (c: string) => c.toUpperCase())}`,
                                    )}
                                    color={statusColor(session.status)}
                                    size="small"
                                  />
                                  {session.is_optimization && (
                                    <Chip
                                      label={t('agents.sessions.optimization')}
                                      color="secondary"
                                      size="small"
                                      variant="outlined"
                                      data-testid="session-optimization-chip"
                                    />
                                  )}
                                </Box>
                              </TableCell>
                              <TableCell>
                                <Typography variant="body2" fontSize={12}>
                                  {new Date(session.created_at).toLocaleString()}
                                </Typography>
                              </TableCell>
                              <TableCell align="right">
                                <Button
                                  size="small"
                                  endIcon={<OpenInNewIcon fontSize="small" />}
                                  onClick={() => {
                                    setSelectedSessionId(session.id)
                                    setExecutionDetailsDialogOpen(true)
                                  }}
                                >
                                  {t('agents.sessions.view')}
                                </Button>
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  )}

                  <Box display="flex" justifyContent="flex-end" mt={2}>
                    <Button
                      variant="outlined"
                      size="small"
                      endIcon={<OpenInNewIcon fontSize="small" />}
                      onClick={handleViewAllExecutions}
                    >
                      {t('agents.sessions.viewAllExecutions')}
                    </Button>
                  </Box>
                </TabPanel>

                {/* ── Tab 4: Sessions (conversation agents only) ───────────── */}
                {agentType.input_type === 'conversation' && agentTypeId && (
                  <TabPanel value={activeTab} index={4}>
                    <ConversationSessionsTab agentTypeId={agentTypeId} onClose={onClose} />
                  </TabPanel>
                )}

                {/* ── Tab 5: Optimized Plan (composition + verification + feedback) */}
                {agentTypeId && (
                  <TabPanel value={activeTab} index={5}>
                    <AgentOptimizedPlanTab
                      agentTypeId={agentTypeId}
                      agentTypeName={agentType?.name}
                      optimizedPlanStale={agentType?.optimized_plan_stale === true}
                      onError={setDialogError}
                      onOpenSystemConfig={() => navigate('/system-config')}
                      onViewScript={(step) =>
                        setViewScript({
                          name: step.name ?? null,
                          description: step.description ?? null,
                          python_source: step.python_source ?? null,
                        })
                      }
                    />
                  </TabPanel>
                )}

                {/* ── Tab 6: Clients (third-party integration access grants) ── */}
                {agentTypeId && (
                  <TabPanel value={activeTab} index={6}>
                    <AgentClientsPanel agentTypeId={agentTypeId} />
                  </TabPanel>
                )}
              </Box>
            </>
          )}
        </DialogContent>

        {agentType && (
          <DialogActions sx={{ px: 3, py: 2, borderTop: 1, borderColor: 'divider' }}>
            {/* Optimize is a distinct, gated action — separate from Run. */}
            <AgentOptimizeAction
              variant="button"
              agentTypeId={agentType.id}
              agentTypeName={agentType.name}
              disabled={!agentType.is_active}
              isConversational={isConversationalAgent}
              onTriggered={(sessionId) => {
                setSelectedSessionId(sessionId)
                setExecutionDetailsDialogOpen(true)
              }}
            />
            {isConversation ? (
              <Button
                variant="contained"
                onClick={() => setConversationDialogOpen(true)}
              >
                {t('agents.types.startChat')}
              </Button>
            ) : (
              <Button
                variant="contained"
                onClick={() => setLaunchOpen(true)}
              >
                {t('agents.types.runAgent')}
              </Button>
            )}
          </DialogActions>
        )}
      </Dialog>

      {/* Launch dialog — mounted inside so it shares the agent type context */}
      {agentType && launchOpen && (
        <AgentJobLaunchDialog
          open={true}
          agentType={agentType}
          onClose={() => setLaunchOpen(false)}
          onLaunched={(sessionId) => {
            setLaunchOpen(false)
            setSelectedSessionId(sessionId)
            setExecutionDetailsDialogOpen(true)
          }}
        />
      )}

      {/* Role view dialog — reuse AgentRoleDialog in view mode */}
      {roleViewOpen && (
        <AgentRoleDialog
          open={true}
          editRole={currentRole ?? null}
          mode="view"
          onClose={() => setRoleViewOpen(false)}
          onSaved={async () => {}}
        />
      )}

      {/* Identity view dialog */}
      {identityViewOpen && (
        <AgentIdentityViewDialog
          open={true}
          identityId={agentType?.identity_id ?? null}
          onClose={() => setIdentityViewOpen(false)}
        />
      )}

      {/* Agent executions dialog */}
      {executionsDialogOpen && (
        <AgentExecutionsDialog
          open={true}
          onClose={() => setExecutionsDialogOpen(false)}
          agentTypeId={agentTypeId ?? undefined}
          agentTypeName={agentType?.name}
        />
      )}

      {/* Agent execution details dialog */}
      {selectedSessionId && executionDetailsDialogOpen && (
        <AgentExecutionDetailsDialog
          open={true}
          onClose={() => {
            setExecutionDetailsDialogOpen(false)
            setSelectedSessionId(null)
          }}
          sessionId={selectedSessionId}
          onSessionCompleted={() => {
            if (!agentTypeId) return
            // An optimization (or run) started from this dialog just finished:
            // refresh the agent type, its plan state and its session list so
            // the dialog behind the execution view is not stale.
            void queryClient.invalidateQueries({
              queryKey: ['agents', 'types', agentTypeId],
            })
            void queryClient.invalidateQueries({ queryKey: ['agents', 'types'] })
            void queryClient.invalidateQueries({ queryKey: ['agents', 'sessions'] })
            void queryClient.invalidateQueries({ queryKey: ['scripts'] })
          }}
        />
      )}

      {/* Conversation dialog */}
      {conversationDialogOpen && (
        <ConversationDialog
          open={true}
          sessionId={null}
          agentTypeId={agentTypeId ?? ''}
          agentTypeName={agentType?.name ?? 'Agent'}
          onClose={() => setConversationDialogOpen(false)}
        />
      )}

      {/* Script view dialog — opened directly from the Optimized Plan tab */}
      <ScriptViewDialog
        open={viewScript !== null}
        script={viewScript}
        onClose={() => setViewScript(null)}
      />

      {/* SOP view — reuse SopEditor in view mode */}
      {sopViewSop && (
        <SopEditor
          open={sopViewOpen}
          sop={sopViewSop}
          mode="view"
          onClose={() => setSopViewOpen(false)}
          onSaved={() => setSopViewOpen(false)}
        />
      )}

      {/* Skill view — reuse SkillEditor in view mode */}
      {skillViewSkill && (
        <SkillEditor
          open={skillViewOpen}
          skill={skillViewSkill}
          mode="view"
          onClose={() => setSkillViewOpen(false)}
          onSaved={() => setSkillViewOpen(false)}
        />
      )}

      {/* Delegated Agent Type dialog — reuse AgentTypeDetailsDialog */}
      {agentTypeViewOpen && (
        <AgentTypeDetailsDialog
          open={agentTypeViewOpen}
          agentTypeId={agentTypeViewId}
          onClose={() => {
            setAgentTypeViewOpen(false)
            setAgentTypeViewId(null)
          }}
        />
      )}
    </>
  )
}

