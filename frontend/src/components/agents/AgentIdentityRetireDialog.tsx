import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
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
  Typography,
} from '@mui/material'
import { useQueryClient } from '@tanstack/react-query'
import { retireAgentIdentity } from '../../api/agentIdentityApi'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import type { AgentIdentity } from '../../types'
import { invalidateIdentityAndUsage } from '../../utils/identityQueries'

interface AgentIdentityRetireDialogProps {
  open: boolean
  identity: AgentIdentity | null
  onClose: () => void
  /** Called after a successful retire (the row stays visible, now Deprovisioned). */
  onSaved?: () => Promise<void> | void
}

/**
 * Retire (deprovision) confirmation for a built-in identity.
 *
 * Explains the Active → Suspended → Deprovisioned outcome, that history is
 * retained, that the identity cannot be newly bound, and that already-linked
 * agent types must be re-pointed. Follows the Dialog Error Handling Standard.
 */
export function AgentIdentityRetireDialog({
  open,
  identity,
  onClose,
  onSaved,
}: AgentIdentityRetireDialogProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (open) {
      setDialogError(null)
      setSaving(false)
    }
  }, [open])

  const handleClose = () => {
    onClose()
    setDialogError(null)
  }

  const handleRetire = async () => {
    if (!identity) return
    try {
      setSaving(true)
      setDialogError(null)
      await retireAgentIdentity(identity.id)
      await invalidateIdentityAndUsage(queryClient)
      await onSaved?.()
      handleClose()
    } catch (err) {
      setDialogError(err)
    } finally {
      setSaving(false)
    }
  }

  const lifecycleChip = (
    key: string,
    color: 'success' | 'warning' | 'default',
  ) => (
    <Chip
      size="small"
      color={color}
      label={t(`agents.identities.${key}`)}
      sx={{ fontWeight: 600 }}
    />
  )

  return (
    <Dialog open={open} onClose={handleClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        {t('agents.identities.retireTitle')}
        <Typography variant="body2" color="text.secondary" mt={0.5}>
          {t('agents.identities.retireSubtitle', { name: identity?.name ?? '' })}
        </Typography>
      </DialogTitle>

      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}

        <Typography variant="body2" sx={{ lineHeight: 1.6 }}>
          {t('agents.identities.retireBody', { name: identity?.name ?? '' })}
        </Typography>

        <Box display="flex" alignItems="center" gap={1} flexWrap="wrap" mt={2}>
          {lifecycleChip('retireLifecycleActive', 'success')}
          <Typography variant="caption" color="text.secondary">
            →
          </Typography>
          {lifecycleChip('retireLifecycleSuspended', 'warning')}
          <Typography variant="caption" color="text.secondary">
            →
          </Typography>
          {lifecycleChip('retireLifecycleDeprovisioned', 'default')}
        </Box>

        <Alert severity="warning" sx={{ mt: 2 }}>
          <Typography variant="body2" fontWeight={600}>
            {t('agents.identities.retireHistoryTitle')}
          </Typography>
          <Typography variant="body2" mt={0.25}>
            {t('agents.identities.retireHistoryBody')}
          </Typography>
        </Alert>

        <Typography variant="caption" color="text.secondary" display="block" mt={2}>
          {t('agents.identities.retireMutedNote')}
        </Typography>
      </DialogContent>

      <DialogActions>
        <Button onClick={handleClose} disabled={saving}>
          {t('app.cancel')}
        </Button>
        <Button
          color="warning"
          variant="contained"
          onClick={handleRetire}
          disabled={saving || !identity}
          startIcon={saving ? <CircularProgress size={16} color="inherit" /> : undefined}
        >
          {t('agents.identities.retireConfirm')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}
