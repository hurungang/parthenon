import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  TextField,
  Typography,
  IconButton,
  Tooltip,
} from '@mui/material'
import CloseIcon from '@mui/icons-material/Close'
import CodeIcon from '@mui/icons-material/Code'
import { AgentTypeDetailsDialog } from '../../components/agents/AgentTypeDetailsDialog'
import EditIcon from '@mui/icons-material/Edit'
import { useQuery } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import QuotaBlockedAlert from '../../components/tenant/QuotaBlockedAlert'
import { DynamicSchemaForm } from '../../components/DynamicSchemaForm'
import { StructuredInputForm, validateStructuredInput } from '../../components/agents/StructuredInputForm'
import { useDataType, useDataTypes } from '../../hooks/useDataTypes'
import type { AgentJob, AgentRole, AgentType, Skill, Sop } from '../../types'
import type { OptimizedPlanView } from '../../components/agents/AgentOptimizedPlanTab'

interface AgentJobLaunchDialogProps {
  open: boolean
  agentType: AgentType
  onClose: () => void
  onLaunched: (sessionId: string) => void
}

/**
 * Dialog for launching a new agent session.
 * Renders the appropriate input form based on the agent type's input_type:
 *   - "none"         → confirm only
 *   - "typed"        → JSON text input based on input_schema
 *   - "conversation" → initial message text area
 *
 * Run is execution-only: it always uses the agent's own system/skill
 * instructions. Optimization is a separate, gated action (see
 * `AgentOptimizeAction`, plus the Optimized Plan tab's chat/help) and
 * implementation-plan generation is explicit-only, offered from the Plan
 * Preview tab — never from this dialog or as a side effect of saving an agent.
 *
 * Follows the Dialog Error Handling Standard.
 */
export function AgentJobLaunchDialog({
  open,
  agentType,
  onClose,
  onLaunched,
}: AgentJobLaunchDialogProps) {
  const { t } = useTranslation()
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [submitting, setSubmitting] = useState(false)
  const [inputText, setInputText] = useState('')
  const [textInput, setTextInput] = useState('')
  const [agentDialogOpen, setAgentDialogOpen] = useState(false)
  const [typedInputData, setTypedInputData] = useState<Record<string, any>>({})
  const [useRawJson, setUseRawJson] = useState(false)
  const [structuredErrors, setStructuredErrors] = useState<Record<string, string>>({})

  useEffect(() => {
    if (open) {
      setInputText('')
      setTextInput('')
      setTypedInputData({})
      setUseRawJson(false)
      setStructuredErrors({})
      setDialogError(null)
    }
  }, [open])

  // ── Structured input contract (task 5.11) ─────────────────────────────────
  // A typed agent WITH an input data type derives a structured form from the
  // contract; legacy typed agents (free-text schema only) keep the old
  // schema-driven entry; agents without any contract keep the free prompt.
  const inputDataTypeId = agentType.input_data_type_id ?? null
  const hasStructuredInput = agentType.input_type === 'typed' && !!inputDataTypeId
  const { data: inputDataType, isLoading: inputDataTypeLoading } = useDataType(inputDataTypeId ?? '')
  const { data: registryResponse } = useDataTypes({ page: 1, page_size: 100 })
  const structuredRegistry = useMemo(
    () => (hasStructuredInput ? registryResponse?.items ?? [] : []),
    [hasStructuredInput, registryResponse],
  )

  const { data: allRoles } = useQuery<AgentRole[]>({
    queryKey: ['agents', 'roles'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentRole[]>('/agents/roles')
      return data
    },
    enabled: open && !!agentType?.role_id,
  })

  const { data: allSops } = useQuery<Sop[]>({
    queryKey: ['sops'],
    queryFn: async () => {
      const { data } = await apiClient.get<Sop[]>('/sops')
      return data
    },
    enabled: open && !!agentType?.role_id,
  })

  const { data: allSkills } = useQuery<Skill[]>({
    queryKey: ['skills'],
    queryFn: async () => {
      const { data } = await apiClient.get<Skill[]>('/skills')
      return data
    },
    enabled: open && !!agentType?.role_id,
  })

  const { data: optimizedPlan } = useQuery<OptimizedPlanView>({
    queryKey: ['agents', 'types', agentType.id, 'optimized-plan'],
    queryFn: async () => {
      const { data } = await apiClient.get<OptimizedPlanView>(
        `/agents/types/${agentType.id}/optimized-plan`,
      )
      return data
    },
    enabled: open,
    retry: false,
  })
  const hasReadyOptimizedPlan = optimizedPlan?.status === 'ready'

  const currentRole = allRoles?.find((r) => r.id === agentType?.role_id)
  const roleSops = (allSops ?? []).filter((s) => currentRole?.sop_ids.includes(s.id))
  const roleSkills = (allSkills ?? []).filter((s) => currentRole?.skill_ids.includes(s.id))

  const planGeneratedAt = agentType?.plan?.generated_at ? new Date(agentType.plan.generated_at) : null

  // Server-declared staleness: push-stamped at config-write time and exposed
  // as a cheap flag (instructions, bindings, data types — timestamps).
  const serverPlanStale = agentType?.plan_stale === true

  const staleDefinitionLabels = useMemo(() => {
    if (!planGeneratedAt) {
      return [] as string[]
    }

    const labels: string[] = []

    if (currentRole?.updated_at && new Date(currentRole.updated_at) > planGeneratedAt) {
      labels.push('role')
    }

    if (roleSops.some((sop) => new Date(sop.updated_at) > planGeneratedAt)) {
      labels.push('SOPs')
    }

    if (roleSkills.some((skill) => new Date(skill.updated_at) > planGeneratedAt)) {
      labels.push('skills')
    }

    return labels
  }, [currentRole?.updated_at, planGeneratedAt, roleSops, roleSkills])

  const planIsStale = serverPlanStale || (!!planGeneratedAt && staleDefinitionLabels.length > 0)
  const handleLaunch = async () => {
    try {
      setDialogError(null)
      setSubmitting(true)

      let inputData: Record<string, unknown> | null = null

      if (agentType.input_type === 'typed') {
        if (hasStructuredInput && inputDataType && !useRawJson) {
          const errors = validateStructuredInput(
            inputDataType.fields,
            typedInputData,
            structuredRegistry,
          )
          if (Object.keys(errors).length > 0) {
            setStructuredErrors(errors)
            throw new Error(t('agents.launch.invalidStructuredInput', {
              defaultValue: 'Fix the highlighted fields before launching.',
            }))
          }
          inputData = Object.keys(typedInputData).length > 0 ? typedInputData : null
        } else {
          inputData = inputText.trim() ? (JSON.parse(inputText) as Record<string, unknown>) : null
        }
      } else if (agentType.input_type === 'conversation') {
        inputData = { message: inputText }
      } else if (agentType.input_type === 'text') {
        inputData = { text: textInput }
      }

      // Execution-only launch: no `optimize` field — the backend runs the
      // agent with its own instructions. NOTE: stale plans are server-gated
      // (push-stamped stale flag → excluded) and surfaced via the stale alert.
      const { data } = await apiClient.post<AgentJob>('/agents/sessions', {
        agent_type_id: agentType.id,
        input_data: inputData,
      })

      onLaunched(data.id)
    } catch (err) {
      setDialogError(err)
    } finally {
      setSubmitting(false)
    }
  }

  const schemaHint = agentType.input_schema
    ? JSON.stringify(agentType.input_schema, null, 2)
    : undefined
  const schemaForForm = agentType.input_schema ? JSON.stringify(agentType.input_schema) : ''

  return (
    <Dialog
      open={open}
      onClose={() => { onClose(); setDialogError(null) }}
      maxWidth="lg"
      fullWidth
    >
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <Box>
          {t('agents.sessions.launchTitle', { name: agentType.name })}
        </Box>
        <Box display="flex" alignItems="center" gap={1}>
          <Button
            size="small"
            variant="outlined"
            data-testid="view-agent-link"
            onClick={() => setAgentDialogOpen(true)}
          >
            {t('agents.sessions.viewAgent', { defaultValue: 'View agent' })}
          </Button>
          <IconButton size="small" onClick={onClose} aria-label="close">
            <CloseIcon />
          </IconButton>
        </Box>
      </DialogTitle>

      <DialogContent dividers>
        {dialogError ? (
          <QuotaBlockedAlert error={dialogError} fallbackMessage={t('app.error')} />
        ) : null}

        {agentType.input_type !== 'conversation' && (
          planIsStale ? (
            <Alert severity="warning" sx={{ mb: 1 }} data-testid="stale-plan-note">
              {t('agents.sessions.plansStaleAlert', {
                defaultValue:
                  'The implementation plan and/or optimization plan are outdated (the agent changed after they were generated). Both are excluded from this run — it uses the model path. Regenerate the plan and re-optimize after a fresh run to restore scripted execution.',
              })}
            </Alert>
          ) : hasReadyOptimizedPlan ? (
            <Alert severity="info" sx={{ mb: 1 }} data-testid="run-execution-only-hint">
              {t('agents.sessions.optimizedPlanPresent')}
            </Alert>
          ) : (
            <Alert severity="info" sx={{ mb: 1 }} data-testid="run-execution-only-hint">
              {t('agents.sessions.modelPath')}
            </Alert>
          )
        )}

        <Box display="flex" flexDirection="column" gap={2} pt={1}>
          {agentType.input_type === 'none' && (
            <Alert severity="info">{t('agents.sessions.confirmLaunch')}</Alert>
          )}

          {agentType.input_type === 'typed' && hasStructuredInput && inputDataTypeLoading && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, my: 2 }} data-testid="launch-contract-loading">
              <CircularProgress size={20} />
              <Typography variant="body2" color="text.secondary">
                {t('agents.launch.contractLoading', { defaultValue: 'Loading the input contract…' })}
              </Typography>
            </Box>
          )}
          {agentType.input_type === 'typed' && hasStructuredInput && inputDataType && !useRawJson && (
            <Box>
              <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
                <Typography variant="body2" color="text.secondary">
                  {t('agents.launch.structuredInputHint', {
                    name: inputDataType.name,
                    defaultValue: 'Structured input — {{name}} contract. Required fields are marked *.',
                  })}
                </Typography>
                <Tooltip title={t('agents.sessions.useRawJson')}>
                  <IconButton size="small" onClick={() => setUseRawJson(true)}>
                    <CodeIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
              <StructuredInputForm
                dataType={inputDataType}
                value={typedInputData}
                onChange={(v) => {
                  setTypedInputData(v)
                  setStructuredErrors({})
                }}
                errors={structuredErrors}
                registry={structuredRegistry}
              />
            </Box>
          )}

          {agentType.input_type === 'typed' && (!hasStructuredInput || useRawJson) && (
            <Box>
              <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
                <Typography variant="body2" color="text.secondary">
                  {useRawJson
                    ? t('agents.sessions.typedInputHintRaw')
                    : t('agents.sessions.typedInputHint')}
                </Typography>
                {hasStructuredInput && (
                  <Tooltip title={t('agents.sessions.useFormInput')}>
                    <IconButton size="small" onClick={() => { setUseRawJson(false); setStructuredErrors({}) }}>
                      <EditIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                )}
              </Box>

              {useRawJson ? (
                <Box>
                  {schemaHint && (
                    <Box
                      component="pre"
                      sx={{
                        bgcolor: 'grey.50',
                        border: 1,
                        borderColor: 'divider',
                        borderRadius: 1,
                        p: 1,
                        fontSize: 12,
                        overflow: 'auto',
                        mb: 1,
                      }}
                    >
                      {schemaHint}
                    </Box>
                  )}
                  <TextField
                    label={t('agents.sessions.inputData')}
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    fullWidth
                    multiline
                    rows={5}
                    placeholder='{"key": "value"}'
                    inputProps={{ style: { fontFamily: 'monospace', fontSize: 13 } }}
                  />
                </Box>
              ) : (
                <DynamicSchemaForm
                  schema={schemaForForm}
                  value={typedInputData}
                  onChange={setTypedInputData}
                />
              )}
            </Box>
          )}

          {agentType.input_type === 'text' && (
            <TextField
              label={agentType.input_description || t('agents.launch.textInputLabel')}
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              fullWidth
              required
              multiline
              rows={4}
              data-testid="text-input-field"
            />
          )}

          {agentType.input_type === 'conversation' && (
            <TextField
              label={t('agents.sessions.initialMessage')}
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              fullWidth
              multiline
              rows={4}
              placeholder={t('agents.sessions.initialMessagePlaceholder')}
            />
          )}
        </Box>
      </DialogContent>

      <DialogActions>
        <Button onClick={() => { onClose(); setDialogError(null) }} disabled={submitting}>
          {t('app.cancel')}
        </Button>
        <Button
          variant="contained"
          onClick={() => void handleLaunch()}
          disabled={
            submitting ||
            (agentType.input_type === 'conversation' && !inputText.trim()) ||
            (agentType.input_type === 'text' && !textInput.trim())
          }
        >
          {submitting ? t('agents.sessions.launching') : t('agents.sessions.launch')}
        </Button>
      </DialogActions>
      {/* Agent type details dialog opened from the header "View agent" link
          (same pattern as the execution details dialog header). */}
      {agentDialogOpen && (
        <AgentTypeDetailsDialog
          open
          agentTypeId={agentType.id}
          onClose={() => setAgentDialogOpen(false)}
          initialTab={0}
        />
      )}
    </Dialog>
  )
}
