/**
 * PlatformSettingsPage — platform configuration including the tenancy
 * switch and the platform email integration.
 *
 * Enabling multi-tenancy is a major, one-way-feeling operation: the page shows
 * an explicit adoption warning and requires typing a confirmation phrase
 * before the toggle is sent.  Platform email is a separate, singleton
 * deployment-level sender — it is independent of the tenancy switch and never
 * a tenant notification channel.  Errors surface per the dialog error handling
 * standard.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  FormControlLabel,
  Paper,
  Switch,
  TextField,
  Typography,
} from '@mui/material'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  getPlatformSettings,
  updatePlatformSetting,
} from '../../api/platformAdminApi'
import {
  getPlatformEmailIntegration,
  savePlatformEmailIntegration,
} from '../../api/platformEmailApi'
import { EmailIntegrationCard } from '../../components/platform/EmailIntegrationCard'
import { EmailIntegrationDialog } from '../../components/platform/EmailIntegrationDialog'
import { TestSendDialog } from '../../components/platform/TestSendDialog'
import {
  RemoveIntegrationDialog,
  type IntegrationDestructiveMode,
} from '../../components/platform/RemoveIntegrationDialog'
import { PlatformDeliveryRecordTable } from '../../components/platform/PlatformDeliveryRecordTable'

const CONFIRM_PHRASE = 'ENABLE'

export function PlatformSettingsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [adoptionResult, setAdoptionResult] = useState<string | null>(null)
  const [editOpen, setEditOpen] = useState(false)
  const [testOpen, setTestOpen] = useState(false)
  const [destructiveMode, setDestructiveMode] = useState<IntegrationDestructiveMode | null>(null)

  const settingsQuery = useQuery({
    queryKey: ['platform', 'settings'],
    queryFn: getPlatformSettings,
  })

  const integrationQuery = useQuery({
    queryKey: ['platform', 'email-integration'],
    queryFn: getPlatformEmailIntegration,
  })

  const integration = integrationQuery.data ?? null

  const toggleMutation = useMutation({
    mutationFn: (enabled: boolean) =>
      updatePlatformSetting('multi_tenancy_enabled', enabled),
    onSuccess: (data) => {
      setConfirmOpen(false)
      setConfirmText('')
      const adoption = data.adoption
      if (data.multi_tenancy_enabled) {
        setAdoptionResult(
          t('platform.settings.adoptionDone', {
            tables: adoption?.backfilled_tables ?? 0,
            admins: adoption?.memberships_granted ?? 0,
          }),
        )
      } else {
        setAdoptionResult(t('platform.settings.disableDone'))
      }
      void queryClient.invalidateQueries({ queryKey: ['platform'] })
    },
    onError: (err) => {
      setDialogError(err)
    },
  })

  const enableMutation = useMutation({
    mutationFn: () => savePlatformEmailIntegration({ enabled: true }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['platform', 'email-integration'] })
    },
    onError: (err) => {
      setDialogError(err)
    },
  })

  const enabled = settingsQuery.data?.multi_tenancy_enabled ?? false
  const busy = toggleMutation.isPending || settingsQuery.isLoading

  return (
    <Box p={3}>
      <Typography variant="h5" mb={2}>
        {t('platform.settings.title')}
      </Typography>

      {adoptionResult && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setAdoptionResult(null)}>
          {adoptionResult}
        </Alert>
      )}
      {dialogError != null && !confirmOpen && (
        <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
      )}

      <Card>
        <CardContent>
          <Box display="flex" alignItems="center" justifyContent="space-between">
            <Box>
              <Box display="flex" alignItems="center" gap={0.5}>
                <Typography variant="h6">{t('platform.settings.tenancySwitch')}</Typography>
                <HelpPopover
                  ariaLabel={t('common.help')}
                  title={t('platform.settings.tenancySwitch')}
                  testId="tenancy-help"
                >
                  <Typography component="p" variant="body2">
                    {t('platform.settings.tenancyHelp')}
                  </Typography>
                  {enabled && (
                    <Typography component="p" variant="body2">
                      {t('platform.settings.tenancyOnNote')}
                    </Typography>
                  )}
                </HelpPopover>
              </Box>
            </Box>
            {busy ? (
              <CircularProgress size={26} />
            ) : (
              <FormControlLabel
                control={
                  <Switch
                    checked={enabled}
                    data-testid="tenancy-switch"
                    onChange={() => {
                      clearDialogError()
                      if (!enabled) {
                        setConfirmOpen(true)
                      } else {
                        toggleMutation.mutate(false)
                      }
                    }}
                  />
                }
                label={
                  enabled
                    ? t('platform.settings.tenancyOn')
                    : t('platform.settings.tenancyOff')
                }
              />
            )}
          </Box>
        </CardContent>
      </Card>

      {/* Platform email — a separate, deployment-level sender. */}
      <Box mt={3}>
        {integrationQuery.isError && (
          <Alert severity="error" sx={{ mb: 1 }}>
            {t('platformEmail.card.loadError')}
          </Alert>
        )}
        <EmailIntegrationCard
          integration={integration}
          loading={integrationQuery.isLoading}
          enablePending={enableMutation.isPending}
          onEdit={() => {
            clearDialogError()
            setEditOpen(true)
          }}
          onTest={() => {
            clearDialogError()
            setTestOpen(true)
          }}
          onDisable={() => {
            clearDialogError()
            setDestructiveMode('disable')
          }}
          onRemove={() => {
            clearDialogError()
            setDestructiveMode('remove')
          }}
          onEnable={() => {
            clearDialogError()
            enableMutation.mutate()
          }}
        />
      </Box>

      <Box mt={3}>
        <PlatformDeliveryRecordTable configured={integration?.configured ?? false} />
      </Box>

      <EmailIntegrationDialog
        open={editOpen}
        integration={integration}
        onClose={() => setEditOpen(false)}
      />
      <TestSendDialog
        open={testOpen}
        integration={integration}
        onClose={() => setTestOpen(false)}
      />
      <RemoveIntegrationDialog
        open={destructiveMode !== null}
        mode={destructiveMode ?? 'disable'}
        onClose={() => setDestructiveMode(null)}
      />

      {/* Enable confirmation dialog — irreversible adoption warning */}
      <Dialog
        open={confirmOpen}
        onClose={() => {
          setConfirmOpen(false)
          setConfirmText('')
        }}
      >
        <DialogTitle>{t('platform.settings.confirmTitle')}</DialogTitle>
        <DialogContent>
          {dialogError != null && (
            <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
          )}
          <DialogContentText mb={2}>{t('platform.settings.confirmWarning')}</DialogContentText>
          <Paper variant="outlined" sx={{ p: 2, mb: 2, bgcolor: 'warning.light' }}>
            <Typography variant="body2">
              {t('platform.settings.confirmDetails')}
            </Typography>
          </Paper>
          <DialogContentText mb={1}>
            {t('platform.settings.confirmPrompt', { phrase: CONFIRM_PHRASE })}
          </DialogContentText>
          <TextField
            size="small"
            fullWidth
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            data-testid="tenancy-confirm-input"
          />
        </DialogContent>
        <DialogActions>
          <Button
            onClick={() => {
              setConfirmOpen(false)
              setConfirmText('')
              clearDialogError()
            }}
          >
            {t('app.cancel')}
          </Button>
          <Button
            variant="contained"
            color="warning"
            disabled={confirmText !== CONFIRM_PHRASE || toggleMutation.isPending}
            onClick={() => toggleMutation.mutate(true)}
          >
            {t('platform.settings.confirmEnable')}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}
