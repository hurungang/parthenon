import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Alert, Button, IconButton, Snackbar, Tooltip } from '@mui/material'
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesome'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import {
  localizeOptimizationGateReason,
  useOptimizationGate,
} from '../../hooks/useOptimizationGate'
import { extractOptimizeGateFailure } from '../../utils/errorUtils'
import type { AgentJob } from '../../types'

export interface AgentOptimizeActionProps {
  agentTypeId: string
  agentTypeName?: string | null
  /**
   * `icon` for dense action rows / headers, `button` for dialog footers.
   */
  variant?: 'icon' | 'button'
  /** Extra disabling (e.g. the agent itself is inactive). */
  disabled?: boolean
  /**
   * Fallback conversational hint from the caller (`input_type`). The gate's
   * `is_conversational` is authoritative once loaded; this keeps the action
   * hidden from the first render for conversational agents.
   */
  isConversational?: boolean
  /**
   * Dense list rows: do NOT read the optimization gate up front. A list page
   * renders one action per row, so eager gate reads would fire one request
   * per row (plus polling). Clicking still works — the backend re-checks the
   * gate and a structured 412 is surfaced as a snackbar.
   */
  deferGate?: boolean
  /** Called with the created optimization session id on success. */
  onTriggered?: (sessionId: string) => void
}

/**
 * Shared one-shot Optimize action — distinct from Run.
 *
 * Starts directly (no pre-run confirmation dialog: the explanation lives in the
 * Optimized Plan tab's help icon and in the chat). The gate is still read first:
 * conversational agents hide the action; other blockers disable it with the
 * localized reason in the tooltip. A rare post-click failure is shown as a
 * lightweight snackbar.
 */
export function AgentOptimizeAction({
  agentTypeId,
  variant = 'icon',
  disabled = false,
  isConversational = false,
  deferGate = false,
  onTriggered,
}: AgentOptimizeActionProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  // Deferred list rows read the gate on first hover/focus, not on mount: a
  // list page renders one action per row, so eager reads + polling would fire
  // a request storm. Until it loads the action is enabled — clicking is always
  // safe because the backend re-checks and returns a structured 412.
  const [gateRequested, setGateRequested] = useState(false)
  const gateEnabled = !isConversational && (!deferGate || gateRequested)
  const { data: gate, isError: gateError } = useOptimizationGate(
    agentTypeId,
    gateEnabled,
  )
  const gatePending = deferGate && !gateRequested

  const optimizeMutation = useMutation({
    mutationFn: async () => {
      const { data } = await apiClient.post<AgentJob>('/agents/sessions/optimize', {
        agent_type_id: agentTypeId,
      })
      return data
    },
  })

  // No plan and no optimization capability exist for conversational agents.
  if (isConversational || gate?.is_conversational === true) {
    return null
  }

  const canOptimize = gatePending ? true : gate?.can_optimize === true
  const inFlight = !gatePending && gate?.optimization_in_flight === true
  const isDisabled = disabled || !canOptimize || inFlight || optimizeMutation.isPending
  const tooltip = gatePending
    ? t('agents.optimize.actionTooltip')
    : gateError
      ? t('agents.optimize.gateUnmetFallback')
      : gate === undefined
        ? t('agents.optimize.gateChecking')
        : inFlight
          ? t('agents.optimize.actionTooltipRunning')
          : canOptimize
            ? t('agents.optimize.actionTooltip')
            : (localizeOptimizationGateReason(t, gate.reason_code, gate.reason) ??
              t('agents.optimize.gateUnmetFallback'))

  const label = t('agents.optimize.action')

  const handleTrigger = async () => {
    if (isDisabled) return
    setErrorMessage(null)
    try {
      const job = await optimizeMutation.mutateAsync()
      // The plan is authored asynchronously — refresh the agent scope, the
      // optimized plan and the sessions list so the dialog picks it up.
      await queryClient.invalidateQueries({ queryKey: ['agents', 'types', agentTypeId] })
      await queryClient.invalidateQueries({ queryKey: ['agents', 'sessions'] })
      onTriggered?.(job.id)
    } catch (err) {
      const failure = extractOptimizeGateFailure(err)
      const message = failure
        ? (localizeOptimizationGateReason(t, failure.reason_code, failure.reason) ??
          t('agents.optimize.gateUnmetFallback'))
        : err instanceof Error
          ? err.message
          : t('agents.optimize.gateUnmetFallback')
      setErrorMessage(message)
    }
  }

  return (
    <>
      <Tooltip title={tooltip}>
        {/* Disabled buttons do not emit hover events — the span keeps the
            explanatory tooltip reachable while the action is gated. It also
            triggers the deferred gate read for dense list rows. */}
        <span
          style={{ display: 'inline-flex' }}
          onMouseEnter={deferGate ? () => setGateRequested(true) : undefined}
          onFocus={deferGate ? () => setGateRequested(true) : undefined}
        >
          {variant === 'button' ? (
            <Button
              variant="outlined"
              color="secondary"
              size="small"
              startIcon={<AutoAwesomeIcon />}
              disabled={isDisabled}
              onClick={() => void handleTrigger()}
              aria-label={label}
              data-testid="optimize-agent-action"
            >
              {label}
            </Button>
          ) : (
            <IconButton
              size="small"
              color="secondary"
              aria-label={label}
              disabled={isDisabled}
              onClick={() => void handleTrigger()}
              data-testid="optimize-agent-action"
            >
              <AutoAwesomeIcon fontSize="small" />
            </IconButton>
          )}
        </span>
      </Tooltip>

      <Snackbar
        open={errorMessage !== null}
        autoHideDuration={8000}
        onClose={() => setErrorMessage(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      >
        <Alert
          severity="warning"
          onClose={() => setErrorMessage(null)}
          data-testid="optimize-start-error"
        >
          {errorMessage}
        </Alert>
      </Snackbar>
    </>
  )
}
