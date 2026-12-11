/**
 * RemoveIntegrationDialog — the two destructive integration actions.
 *
 * `disable` keeps the configuration and the stored credential and explains
 * that availability reads not configured while the integration is off.
 * `remove` is a deliberate, explicit step: it requires an acknowledgement
 * that the credential is destroyed and email stops until reconfigured, and
 * delivery history survives.
 *
 * Both actions invalidate the integration + delivery-record queries and clear
 * their error state on close.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  List,
  ListItem,
  ListItemText,
  Typography,
} from '@mui/material'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  removePlatformEmailIntegration,
  savePlatformEmailIntegration,
} from '../../api/platformEmailApi'

export type IntegrationDestructiveMode = 'disable' | 'remove'

interface RemoveIntegrationDialogProps {
  open: boolean
  mode: IntegrationDestructiveMode
  onClose: () => void
}

function invalidateIntegration(queryClient: ReturnType<typeof useQueryClient>) {
  void queryClient.invalidateQueries({ queryKey: ['platform', 'email-integration'] })
  void queryClient.invalidateQueries({
    queryKey: ['platform', 'email-integration', 'deliveries'],
  })
}

export function RemoveIntegrationDialog({
  open,
  mode,
  onClose,
}: RemoveIntegrationDialogProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const [acknowledged, setAcknowledged] = useState(false)

  useEffect(() => {
    if (!open) return
    clearDialogError()
    setAcknowledged(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode])

  const mutation = useMutation({
    mutationFn: () =>
      mode === 'remove'
        ? removePlatformEmailIntegration()
        : savePlatformEmailIntegration({ enabled: false }),
    onSuccess: () => {
      invalidateIntegration(queryClient)
      onClose()
    },
    onError: (err) => {
      setDialogError(err)
    },
  })

  const isRemove = mode === 'remove'

  return (
    <Dialog
      open={open}
      onClose={() => {
        onClose()
        clearDialogError()
      }}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle>
        {isRemove
          ? t('platformEmail.destructive.removeTitle')
          : t('platformEmail.destructive.disableTitle')}
      </DialogTitle>
      <DialogContent>
        {!!dialogError && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <Typography variant="body2" color="text.secondary" mt={1}>
          {isRemove
            ? t('platformEmail.destructive.removeSubtitle')
            : t('platformEmail.destructive.disableSubtitle')}
        </Typography>

        {isRemove ? (
          <>
            <Alert severity="warning" sx={{ mt: 2 }}>
              <strong>{t('platformEmail.destructive.removeWarningTitle')}</strong>
              <div>{t('platformEmail.destructive.removeWarningBody')}</div>
            </Alert>
            <List dense sx={{ mt: 1 }}>
              <ListItem disableGutters>
                <ListItemText primary={t('platformEmail.destructive.removeImpactRegistration')} />
              </ListItem>
              <ListItem disableGutters>
                <ListItemText primary={t('platformEmail.destructive.removeImpactUnverified')} />
              </ListItem>
              <ListItem disableGutters>
                <ListItemText primary={t('platformEmail.destructive.removeImpactReset')} />
              </ListItem>
              <ListItem disableGutters>
                <ListItemText primary={t('platformEmail.destructive.removeImpactSafe')} />
              </ListItem>
            </List>
            <FormControlLabel
              sx={{ mt: 1, alignItems: 'flex-start' }}
              control={
                <Checkbox
                  checked={acknowledged}
                  onChange={(e) => setAcknowledged(e.target.checked)}
                  sx={{ mt: -0.5 }}
                />
              }
              label={t('platformEmail.destructive.removeAck')}
            />
          </>
        ) : (
          <>
            <Alert severity="warning" sx={{ mt: 2 }}>
              <strong>{t('platformEmail.destructive.disableWarningTitle')}</strong>
              <div>{t('platformEmail.destructive.disableWarningBody')}</div>
            </Alert>
            <Typography variant="caption" color="text.secondary" display="block" mt={1.5}>
              {t('platformEmail.destructive.disableHint')}
            </Typography>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button
          onClick={() => {
            onClose()
            clearDialogError()
          }}
        >
          {t('app.cancel')}
        </Button>
        <Button
          variant="contained"
          color="error"
          onClick={() => mutation.mutate()}
          disabled={(isRemove && !acknowledged) || mutation.isPending}
        >
          {mutation.isPending
            ? t('platformEmail.destructive.working')
            : isRemove
              ? t('platformEmail.destructive.removeConfirm')
              : t('platformEmail.destructive.disableConfirm')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default RemoveIntegrationDialog
