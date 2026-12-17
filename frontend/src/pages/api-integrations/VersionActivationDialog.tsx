import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  Table,
  TableBody,
  TableCell,
  TableRow,
  Typography,
} from '@mui/material'
import CloseIcon from '@mui/icons-material/Close'
import CheckIcon from '@mui/icons-material/Check'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  useActivateApiIntegration,
  useActivateApiVersion,
} from '../../hooks/useApiIntegrations'
import type { ApiIntegrationVersionSummary } from '../../types'
import {
  formatDateTime,
  versionExposedCount,
  versionStatusColor,
  versionStatusLabel,
  versionTotalCount,
} from './apiIntegrationUtils'

export interface VersionActivationDialogProps {
  open: boolean
  integrationId: string
  integrationName: string
  version: ApiIntegrationVersionSummary | null
  /** Post-upgrade prompt (Activate / Not now), versions table, or wizard integration activation. */
  origin?: 'upgrade' | 'versions' | 'integration'
  onClose: () => void
  onActivated?: (version: ApiIntegrationVersionSummary | null) => void
  onActivationError?: (error: unknown) => void
}

export function VersionActivationDialog({
  open,
  integrationId,
  integrationName,
  version,
  origin = 'versions',
  onClose,
  onActivated,
  onActivationError,
}: VersionActivationDialogProps) {
  const { t } = useTranslation()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const activateVersion = useActivateApiVersion()
  const activateIntegration = useActivateApiIntegration()

  useEffect(() => {
    if (open) clearDialogError()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, version?.id])

  const isIntegrationActivation = origin === 'integration'
  const total = version ? versionTotalCount(version) : 0
  const exposed = version ? versionExposedCount(version) : 0
  const busy = activateVersion.isPending || activateIntegration.isPending

  const close = () => {
    clearDialogError()
    onClose()
  }

  const handleConfirm = async () => {
    try {
      clearDialogError()
      let activated: ApiIntegrationVersionSummary | null = version
      if (isIntegrationActivation) {
        const result = await activateIntegration.mutateAsync({ integrationId })
        const errors = Array.isArray(result?.errors) ? result.errors : []
        if (errors.length > 0) {
          const message = errors
            .map((item) =>
              typeof item === 'string' ? item : item?.message ?? item?.detail ?? '',
            )
            .filter(Boolean)
            .join(' ')
          throw new Error(message || t('apiIntegrations.activation.errorTitle'))
        }
        activated = result?.active_version ?? version
      } else {
        if (!version) return
        const result = await activateVersion.mutateAsync({
          integrationId,
          versionId: version.id,
        })
        activated = result?.activated_version ?? version
      }
      onActivated?.(activated)
      clearDialogError()
      onClose()
    } catch (err) {
      setDialogError(err)
      onActivationError?.(err)
    }
  }

  const cancelLabel =
    origin === 'upgrade' ? t('apiIntegrations.activation.notNow') : t('apiIntegrations.activation.cancel')
  const confirmLabel = isIntegrationActivation
    ? t('apiIntegrations.activation.activateIntegration')
    : origin === 'upgrade'
      ? t('apiIntegrations.activation.activate')
      : t('apiIntegrations.activation.activateVersion')

  return (
    <Dialog open={open} onClose={close} maxWidth="sm" fullWidth>
      <DialogTitle>
        <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2}>
          <Box>
            <Box display="flex" alignItems="center" gap={0.5}>
              <Typography variant="h6">
                {isIntegrationActivation || !version
                  ? t('apiIntegrations.activation.titleIntegration')
                  : t('apiIntegrations.activation.title', { version: version.version_number })}
              </Typography>
              <HelpPopover
                ariaLabel={t('apiIntegrations.activation.help.open')}
                title={t('apiIntegrations.activation.help.title')}
                testId="version-activation-help"
              >
                <p>
                  {isIntegrationActivation
                    ? t('apiIntegrations.activation.integrationNote')
                    : t('apiIntegrations.activation.note')}
                </p>
              </HelpPopover>
            </Box>
            <Box display="flex" alignItems="center" gap={1} mt={0.5} flexWrap="wrap">
              <Typography variant="body2" color="text.secondary">
                {integrationName}
              </Typography>
              {version && (
                <Chip
                  label={versionStatusLabel(t, version.status)}
                  color={versionStatusColor(version.status)}
                  size="small"
                />
              )}
            </Box>
          </Box>
          <IconButton size="small" aria-label={cancelLabel} onClick={close}>
            <CloseIcon />
          </IconButton>
        </Box>
      </DialogTitle>
      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        {version && (
          <Table size="small">
            <TableBody>
              <TableRow>
                <TableCell component="th" scope="row">
                  {t('apiIntegrations.activation.operations')}
                </TableCell>
                <TableCell>
                  {t('apiIntegrations.activation.exposedOfTotal', { exposed, total })}
                </TableCell>
              </TableRow>
              <TableRow>
                <TableCell component="th" scope="row">
                  {t('apiIntegrations.activation.created')}
                </TableCell>
                <TableCell>
                  <Typography variant="body2">
                    {version.created_by_name ?? version.created_by_id ?? '—'}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {formatDateTime(version.created_at)}
                  </Typography>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        )}
        {version && exposed === 0 && (
          <Alert severity="warning" sx={{ mt: 2 }}>
            {t('apiIntegrations.activation.zeroExposedWarning')}
          </Alert>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={busy}>
          {cancelLabel}
        </Button>
        <Button
          variant="contained"
          startIcon={<CheckIcon />}
          onClick={() => void handleConfirm()}
          disabled={busy || (!isIntegrationActivation && !version)}
        >
          {confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default VersionActivationDialog
