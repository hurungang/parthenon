import { useState, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useLocation } from 'react-router-dom'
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
  IconButton,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import DeleteIcon from '@mui/icons-material/Delete'
import EditIcon from '@mui/icons-material/Edit'
import RefreshIcon from '@mui/icons-material/Refresh'
import PlayArrowIcon from '@mui/icons-material/PlayArrow'
import { useAgentTypes, useDeleteAgentType } from '../../hooks/useAgentTypes'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import AgentTypeSaveErrorAlert from '../../components/agents/AgentTypeSaveErrorAlert'
import { ConfirmDialog } from '../../components/common/ConfirmDialog'
import apiClient from '../../api/apiClient'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AgentTypeForm,
  defaultAgentTypeFormValues,
  agentTypeToFormValues,
  validateAgentTypeContract,
  type AgentTypeFormValues,
} from './AgentTypeForm'
import { AgentJobLaunchDialog } from './AgentJobLaunchDialog'
import { AgentTypeDetailsDialog } from '../../components/agents/AgentTypeDetailsDialog'
import { AgentExecutionDetailsDialog } from '../../components/agents/AgentExecutionDetailsDialog'
import { AgentOptimizeAction } from '../../components/agents/AgentOptimizeAction'
import { ConversationDialog } from '../../components/agents/ConversationDialog'
import type { AgentIdentity, AgentRole, AgentType } from '../../types'
import { usePagination } from '../../hooks/usePagination'

const SLUG_PATTERN = /^[a-z0-9-]+$/
const TOKEN_BUDGET_UNIT = 1000

/**
 * Responsive table column visibility. Secondary columns collapse on smaller
 * viewports so the list stays readable without horizontal scrolling.
 *
 * xs  → Name + Actions (status shown as a dot next to the name)
 * sm  → + Input Type, Status
 * md  → + Output Type
 * lg  → + Model, Role
 * xl  → + Identity
 */
const COLUMN_VISIBILITY = {
  status: { display: { xs: 'none', sm: 'table-cell' } },
  inputType: { display: { xs: 'none', sm: 'table-cell' } },
  outputType: { display: { xs: 'none', md: 'table-cell' } },
  model: { display: { xs: 'none', lg: 'table-cell' } },
  role: { display: { xs: 'none', lg: 'table-cell' } },
  identity: { display: { xs: 'none', xl: 'table-cell' } },
} as const

/**
 * Fixed column widths keep the table inside its container (no horizontal
 * scrollbar); flexible content truncates with an ellipsis instead.
 */
const COLUMN_WIDTH = {
  actions: { width: { xs: 160, sm: 176 } },
  status: { width: { sm: 104 } },
  inputType: { width: { sm: 112 } },
  outputType: { width: { md: 120 } },
  model: { width: { lg: 190 } },
  role: { width: { lg: 180 } },
  identity: { width: { xl: 190 } },
} as const

const TRUNCATED_CELL = { minWidth: 0 } as const

function rawTokenBudgetToK(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) {
    return '1000'
  }

  return String(Math.max(1, Math.round(value / TOKEN_BUDGET_UNIT)))
}

function tokenBudgetKToRaw(value: string): number {
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return 1000 * TOKEN_BUDGET_UNIT
  }

  return Math.round(parsed * TOKEN_BUDGET_UNIT)
}

/**
 * Agent management page — agent type list, creation/editing, active instance table,
 * and session launch.
 */
export function AgentManagementPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const pag = usePagination()
  const { data: agentTypes, isLoading, error, refetch, isRefetching } = useAgentTypes(pag.limit, pag.offset)
  const queryClient = useQueryClient()

  // Role and identity name resolution for table columns
  const { data: allRoles } = useQuery<AgentRole[]>({
    queryKey: ['agents', 'roles'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentRole[]>('/agents/roles')
      return data
    },
  })
  const { data: allIdentities } = useQuery<AgentIdentity[]>({
    queryKey: ['agents', 'identities'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentIdentity[]>('/agents/identities')
      return data
    },
  })
  const roleMap = new Map((allRoles ?? []).map((r) => [r.id, r.name]))
  const identityMap = new Map((allIdentities ?? []).map((i) => [i.id, i.name]))
  const [detailsDialogTypeId, setDetailsDialogTypeId] = useState<string | null>(null)
  const [detailsDialogInitialTab, setDetailsDialogInitialTab] = useState(0)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [editType, setEditType] = useState<AgentType | null>(null)
  const [form, setForm] = useState<AgentTypeFormValues>(defaultAgentTypeFormValues)
  const [launchType, setLaunchType] = useState<AgentType | null>(null)
  const [launchOpen, setLaunchOpen] = useState(false)
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null)
  const [executionDetailsDialogOpen, setExecutionDetailsDialogOpen] = useState(false)
  const [conversationDialogOpen, setConversationDialogOpen] = useState(false)
  const [conversationAgentType, setConversationAgentType] = useState<AgentType | null>(null)
  const [saving, setSaving] = useState(false)

  // Delete confirmation state
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<AgentType | null>(null)
  const deleteMutation = useDeleteAgentType()
  const invalidAgentName = !!form.name && !SLUG_PATTERN.test(form.name)

  // Auto-open dialog if navigated from chat page with openDialogFor state
  useEffect(() => {
    const state = location.state as { openDialogFor?: string; editAgentType?: AgentType } | null
    if (state?.openDialogFor) {
      setDetailsDialogTypeId(state.openDialogFor)
      setDetailsDialogInitialTab(1) // Plan Preview tab — regenerate from here
      // Clear the state so it doesn't reopen on next navigation
      navigate(location.pathname, { replace: true, state: {} })
    } else if (state?.editAgentType) {
      // Open edit dialog for the agent type passed via state
      // (system agent types are refused inside handleOpenEdit)
      if (!state.editAgentType.is_system) {
        handleOpenEdit(state.editAgentType)
      }
      // Clear the state so it doesn't reopen on next navigation
      navigate(location.pathname, { replace: true, state: {} })
    }
  }, [location, navigate])

  const handleOpenCreate = () => {
    setEditType(null)
    setForm(defaultAgentTypeFormValues)
    setDialogError(null)
    setDialogOpen(true)
  }

  const handleOpenEdit = (at: AgentType) => {
    // System agent types are backend-protected — refuse to open the editor.
    if (at.is_system) return
    setEditType(at)
    setForm(
      agentTypeToFormValues(at, {
        guardrail_max_iterations: at.guardrail_max_iterations ?? 10,
        guardrail_max_delegation_depth: at.guardrail_max_delegation_depth ?? 3,
        guardrail_max_delegated_steps: at.guardrail_max_delegated_steps ?? 20,
        guardrail_execution_timeout_seconds: at.guardrail_execution_timeout_seconds ?? 300,
        guardrail_token_budget: rawTokenBudgetToK(at.guardrail_token_budget),
        guardrail_token_enforcement_mode: at.guardrail_token_enforcement_mode ?? 'observe',
        guardrail_token_fallback_mode: at.guardrail_token_fallback_mode ?? 'observe_and_log',
        guardrail_conversational_token_visibility_mode: at.guardrail_conversational_token_visibility_mode ?? 'enabled',
        guardrail_conversational_continuation_policy: at.guardrail_conversational_continuation_policy ?? 'allow',
      }),
    )
    setDialogError(null)
    setDialogOpen(true)
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      setDialogError(null)
      if (!SLUG_PATTERN.test(form.name)) {
        setDialogError(new Error(t('agents.types.slugNameValidationError')))
        setSaving(false)
        return
      }
      if (form.sop_bindings.length === 0 && form.skill_bindings.length === 0) {
        setDialogError(new Error(t('agents.types.bindings.validationRequired')))
        setSaving(false)
        return
      }
      const contractErrors = validateAgentTypeContract(form)
      if (contractErrors.output_data_type_id || contractErrors.output_type) {
        setDialogError(new Error(t('agents.types.contract.saveBlocked', {
          defaultValue: 'Resolve the result-type contract before saving.',
        })))
        setSaving(false)
        return
      }
      if (contractErrors.input_data_type_id || contractErrors.input_type || contractErrors.input_description) {
        setDialogError(new Error(t('agents.types.contract.saveBlockedInput', {
          defaultValue: 'Resolve the input contract before saving.',
        })))
        setSaving(false)
        return
      }
      const body = {
        name: form.name,
        description: form.description || null,
        identity_id: form.identity_id || null,
        role_id: form.role_id || null,
        model_id: form.model_id || null,
        system_instruction: form.system_instruction || null,
        input_type: form.input_type,
        input_description: form.input_description.trim() || null,
        // Legacy free-text schemas are never edited; when present they are
        // NOT re-sent (undefined = key dropped) so the stored values stay
        // untouched until the operator migrates them (task 5.14).
        input_schema: form.legacy_input_schema ? undefined : null,
        input_data_type_id: form.input_data_type_id || null,
        output_type: form.output_type,
        output_schema: form.legacy_output_schema ? undefined : null,
        output_data_type_id: form.output_data_type_id || null,
        sop_bindings: form.sop_bindings,
        skill_bindings: form.skill_bindings,
        guardrail_max_iterations: form.guardrail_max_iterations,
        guardrail_max_delegation_depth: form.guardrail_max_delegation_depth,
        guardrail_max_delegated_steps: form.guardrail_max_delegated_steps,
        guardrail_execution_timeout_seconds: form.guardrail_execution_timeout_seconds,
        guardrail_token_budget: tokenBudgetKToRaw(form.guardrail_token_budget),
        guardrail_token_enforcement_mode: form.guardrail_token_enforcement_mode,
        guardrail_token_fallback_mode: form.guardrail_token_fallback_mode,
        guardrail_conversational_token_visibility_mode: form.guardrail_conversational_token_visibility_mode,
        guardrail_conversational_continuation_policy: form.guardrail_conversational_continuation_policy,
      }
      let savedAgentType: AgentType
      if (editType) {
        const res = await apiClient.put<AgentType>(`/agents/types/${editType.id}`, body)
        savedAgentType = res.data
      } else {
        const res = await apiClient.post<AgentType>('/agents/types', body)
        savedAgentType = res.data
      }
      setDialogOpen(false)
      await queryClient.invalidateQueries({ queryKey: ['agents', 'types'] })
      // Open agent details dialog on the Agent Topology tab
      setDetailsDialogInitialTab(1)
      setDetailsDialogTypeId(savedAgentType.id)
    } catch (err) {
      setDialogError(err)
    } finally {
      setSaving(false)
    }
  }

  const handleLaunch = (at: AgentType) => {
    if (at.input_type === 'conversation') {
      setConversationAgentType(at)
      setConversationDialogOpen(true)
    } else {
      setLaunchType(at)
      setLaunchOpen(true)
    }
  }

  const handleDeleteClick = (at: AgentType) => {
    setDeleteTarget(at)
    setConfirmDeleteOpen(true)
  }

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return
    try {
      await deleteMutation.mutateAsync(deleteTarget.id)
      setConfirmDeleteOpen(false)
      setDeleteTarget(null)
      if (detailsDialogTypeId === deleteTarget.id) {
        setDetailsDialogTypeId(null)
        setDetailsDialogInitialTab(0)
      }
    } catch {
      // error handled via PermissionDeniedAlert or deleteMutation.error
    }
  }

  return (
    <Box>
      <Box display="flex" justifyContent="space-between" alignItems="center" mb={3}>
        <Typography variant="h4" fontWeight={700}>{t('agents.title')}</Typography>
        <Box display="flex" alignItems="center" gap={1}>
          <Tooltip title={t('app.refresh')}>
            <span>
              <IconButton
                aria-label={t('app.refresh')}
                onClick={() => void refetch()}
                disabled={isRefetching}
              >
                {isRefetching ? <CircularProgress size={20} /> : <RefreshIcon />}
              </IconButton>
            </span>
          </Tooltip>
          <Button variant="contained" startIcon={<AddIcon />} onClick={handleOpenCreate}>
            {t('agents.createType')}
          </Button>
        </Box>
      </Box>

      {isLoading && <CircularProgress />}
      {error && <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />}

      {!isLoading && !error && (
        <TableContainer component={Paper} sx={{ mb: 3 }}>
          <Table
            sx={{
              tableLayout: 'fixed',
              '& .MuiTableCell-root': { px: { xs: 1, sm: 2 } },
            }}
          >
            <TableHead>
              <TableRow>
                <TableCell>{t('app.name')}</TableCell>
                <TableCell sx={{ ...COLUMN_VISIBILITY.inputType, ...COLUMN_WIDTH.inputType }}>
                  {t('agents.types.inputType')}
                </TableCell>
                <TableCell sx={{ ...COLUMN_VISIBILITY.outputType, ...COLUMN_WIDTH.outputType }}>
                  {t('agents.types.outputType')}
                </TableCell>
                <TableCell sx={{ ...COLUMN_VISIBILITY.model, ...COLUMN_WIDTH.model }}>
                  {t('agents.llmModel')}
                </TableCell>
                <TableCell sx={{ ...COLUMN_VISIBILITY.status, ...COLUMN_WIDTH.status }}>
                  {t('app.status')}
                </TableCell>
                <TableCell sx={{ ...COLUMN_VISIBILITY.role, ...COLUMN_WIDTH.role }}>
                  {t('agents.types.role')}
                </TableCell>
                <TableCell sx={{ ...COLUMN_VISIBILITY.identity, ...COLUMN_WIDTH.identity }}>
                  {t('agents.types.identity')}
                </TableCell>
                <TableCell sx={COLUMN_WIDTH.actions}>{t('app.actions')}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {(agentTypes ?? []).map((at) => (
                <TableRow
                  key={at.id}
                  selected={detailsDialogTypeId === at.id}
                  onClick={() => setDetailsDialogTypeId(at.id)}
                  sx={{ cursor: 'pointer' }}
                >
                  <TableCell>
                    <Box display="flex" alignItems="center" gap={1} minWidth={0}>
                      <Tooltip title={at.is_active ? t('app.active') : t('app.inactive')}>
                        <Box
                          component="span"
                          aria-label={at.is_active ? t('app.active') : t('app.inactive')}
                          sx={{
                            display: { xs: 'inline-block', sm: 'none' },
                            width: 8,
                            height: 8,
                            borderRadius: '50%',
                            flexShrink: 0,
                            bgcolor: at.is_active ? 'success.main' : 'grey.400',
                          }}
                        />
                      </Tooltip>
                      <Typography
                        variant="body2"
                        noWrap
                        title={at.name}
                        sx={{ minWidth: 0 }}
                      >
                        {at.name}
                      </Typography>
                      {at.is_system && (
                        <Chip
                          label={t('agents.types.systemBadge')}
                          size="small"
                          color="secondary"
                          variant="outlined"
                          sx={{ flexShrink: 0 }}
                        />
                      )}
                    </Box>
                  </TableCell>
                  <TableCell sx={COLUMN_VISIBILITY.inputType}>
                    <Chip label={at.input_type} size="small" variant="outlined" />
                  </TableCell>
                  <TableCell sx={COLUMN_VISIBILITY.outputType}>
                    <Chip
                      label={at.input_type === 'conversation' ? 'conversation' : at.output_type}
                      size="small"
                      variant="outlined"
                    />
                  </TableCell>
                  <TableCell sx={COLUMN_VISIBILITY.model}>
                    <Typography variant="body2" noWrap sx={TRUNCATED_CELL}>
                      {at.model_id ?? '—'}
                    </Typography>
                  </TableCell>
                  <TableCell sx={COLUMN_VISIBILITY.status}>
                    <Chip
                      label={at.is_active ? t('app.active') : t('app.inactive')}
                      color={at.is_active ? 'success' : 'default'}
                      size="small"
                    />
                  </TableCell>
                  <TableCell sx={COLUMN_VISIBILITY.role}>
                    <Typography variant="body2" noWrap sx={TRUNCATED_CELL}>
                      {at.role_id ? (roleMap.get(at.role_id) ?? '—') : '—'}
                    </Typography>
                  </TableCell>
                  <TableCell sx={COLUMN_VISIBILITY.identity}>
                    <Typography variant="body2" noWrap sx={TRUNCATED_CELL}>
                      {at.identity_id ? (identityMap.get(at.identity_id) ?? '—') : '—'}
                    </Typography>
                  </TableCell>
                  <TableCell
                    onClick={(e) => e.stopPropagation()}
                    sx={{ ...COLUMN_WIDTH.actions, whiteSpace: 'nowrap' }}
                  >
                    <Box display="flex" gap={{ xs: 0.25, sm: 0.5 }}>
                      <Tooltip title={at.input_type === 'conversation' ? t('agents.types.startChat') : t('agents.types.runAgent')}>
                        <IconButton
                          size="small"
                          color="primary"
                          aria-label={at.input_type === 'conversation' ? t('agents.types.startChat') : t('agents.types.runAgent')}
                          onClick={() => handleLaunch(at)}
                        >
                          <PlayArrowIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <AgentOptimizeAction
                        agentTypeId={at.id}
                        agentTypeName={at.name}
                        disabled={!at.is_active}
                        isConversational={at.input_type === 'conversation'}
                        deferGate
                        onTriggered={(sessionId) => {
                          setSelectedSessionId(sessionId)
                          setExecutionDetailsDialogOpen(true)
                        }}
                      />
                      <Tooltip title={at.is_system ? t('agents.types.systemProtected') : t('app.edit')}>
                        <span>
                          <IconButton
                            size="small"
                            aria-label={t('app.edit')}
                            onClick={() => handleOpenEdit(at)}
                            disabled={at.is_system}
                          >
                            <EditIcon fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                      <Tooltip title={at.is_system ? t('agents.types.systemProtected') : t('app.delete')}>
                        <span>
                          <IconButton
                            size="small"
                            aria-label={t('app.delete')}
                            onClick={() => handleDeleteClick(at)}
                            disabled={at.is_system}
                          >
                            <DeleteIcon fontSize="small" color={at.is_system ? 'disabled' : 'error'} />
                          </IconButton>
                        </span>
                      </Tooltip>
                    </Box>
                  </TableCell>
                </TableRow>
              ))}
              {(agentTypes ?? []).length === 0 && (
                <TableRow>
                  <TableCell colSpan={8} align="center">{t('app.noData')}</TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <TablePagination
        component="div"
        count={-1}
        page={pag.page}
        onPageChange={pag.onPageChange}
        rowsPerPage={pag.rowsPerPage}
        onRowsPerPageChange={pag.onRowsPerPageChange}
        rowsPerPageOptions={pag.rowsPerPageOptions}
        labelRowsPerPage={t('app.rowsPerPage')}
        sx={{
          '.MuiTablePagination-toolbar': { px: { xs: 0, sm: 2 } },
          '.MuiTablePagination-selectLabel': { display: { xs: 'none', sm: 'inline' } },
        }}
      />

      {/* Agent Type Details Dialog */}
      {detailsDialogTypeId !== null && (
        <AgentTypeDetailsDialog
          open={true}
          agentTypeId={detailsDialogTypeId}
          initialTab={detailsDialogInitialTab}
          onClose={() => {
            setDetailsDialogTypeId(null)
            setDetailsDialogInitialTab(0)
            void queryClient.invalidateQueries({ queryKey: ['agents', 'types'] })
          }}
        />
      )}

      {/* Create / Edit Agent Type Dialog */}
      <Dialog
        open={dialogOpen}
        onClose={() => { setDialogOpen(false); setDialogError(null) }}
        maxWidth="lg"
        fullWidth
      >
        <DialogTitle>
          {editType ? t('agents.editType') : t('agents.createType')}
        </DialogTitle>
        <DialogContent dividers>
          {/* System agent types are read-only in the editor (defense in
              depth — the edit path is already guarded upstream). */}
          {editType?.is_system && (
            <Alert severity="info" sx={{ mb: 2 }}>
              {t('agents.types.systemReadOnly', {
                defaultValue: t('agents.types.systemProtected'),
              })}
            </Alert>
          )}
          {dialogError ? (
            <AgentTypeSaveErrorAlert error={dialogError} fallbackMessage={t('app.error')} />
          ) : null}
          {saving ? (
            <Box display="flex" flexDirection="column" alignItems="center" py={4}>
              <CircularProgress />
              <Typography mt={2}>{t('agents.generatingPlan', 'Generating implementation plan…')}</Typography>
            </Box>
          ) : (
            <Box
              pt={1}
              sx={editType?.is_system ? { pointerEvents: 'none', opacity: 0.6 } : undefined}
            >
              <AgentTypeForm
                values={form}
                onChange={setForm}
                agentType={editType}
                onClearSaveError={() => setDialogError(null)}
              />
            </Box>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => { setDialogOpen(false); setDialogError(null) }} disabled={saving}>
            {t('app.cancel')}
          </Button>
          {!editType?.is_system && (
            <Button
              variant="contained"
              onClick={handleSave}
              disabled={!form.name.trim() || invalidAgentName || saving || (form.sop_bindings.length === 0 && form.skill_bindings.length === 0)}
            >
              {t('app.save')}
            </Button>
          )}
        </DialogActions>
      </Dialog>

      {/* Session Launch Dialog */}
      {launchType && launchOpen && (
        <AgentJobLaunchDialog
          open={true}
          agentType={launchType}
          onClose={() => { setLaunchOpen(false); setLaunchType(null) }}
          onLaunched={(sessionId) => {
            setLaunchOpen(false)
            setLaunchType(null)
            setSelectedSessionId(sessionId)
            setExecutionDetailsDialogOpen(true)
          }}
        />
      )}

      {/* Execution Details Dialog for non-conversation launches */}
      {executionDetailsDialogOpen && selectedSessionId && (
        <AgentExecutionDetailsDialog
          open={true}
          sessionId={selectedSessionId}
          onClose={() => {
            setExecutionDetailsDialogOpen(false)
            setSelectedSessionId(null)
          }}
        />
      )}

      {/* Conversation Dialog for conversation agents */}
      {conversationAgentType && conversationDialogOpen && (
        <ConversationDialog
          open={true}
          sessionId={null}
          agentTypeId={conversationAgentType.id}
          agentTypeName={conversationAgentType.name}
          onClose={() => {
            setConversationDialogOpen(false)
            setConversationAgentType(null)
            void queryClient.invalidateQueries({ queryKey: ['conversations', 'sessions'] })
          }}
        />
      )}

      {/* Delete Confirmation Dialog */}
      <ConfirmDialog
        open={confirmDeleteOpen}
        title={t('app.delete')}
        message={t('agents.types.deleteConfirm', { name: deleteTarget?.name || '' })}
        confirmText={t('app.delete')}
        confirmColor="error"
        onConfirm={handleConfirmDelete}
        onCancel={() => { setConfirmDeleteOpen(false); setDeleteTarget(null) }}
      />

    </Box>
  )
}
