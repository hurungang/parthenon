/**
 * TestSendDialog — one real test message through the configured platform
 * email integration.
 *
 * Shows the effective sender and provider, takes a validated recipient, and
 * reports the true outcome: delivered (with the time) or failed (with the
 * provider reason).  A not-configured / disabled integration refuses without
 * sending.  The integration and delivery-record queries are invalidated on
 * completion so the card's availability and last-test time refresh without a
 * reload — and a failure never renders success copy.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  TextField,
  Typography,
} from '@mui/material'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  sendPlatformEmailTest,
  type PlatformEmailIntegrationRead,
  type PlatformEmailTestSendResult,
} from '../../api/platformEmailApi'

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

interface TestSendDialogProps {
  open: boolean
  integration: PlatformEmailIntegrationRead | null
  onClose: () => void
}

export function TestSendDialog({ open, integration, onClose }: TestSendDialogProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const [recipient, setRecipient] = useState('')
  const [recipientError, setRecipientError] = useState<string | null>(null)
  const [result, setResult] = useState<PlatformEmailTestSendResult | null>(null)
  const [deliveredAt, setDeliveredAt] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    clearDialogError()
    setResult(null)
    setRecipientError(null)
    setDeliveredAt(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const canSend = !!integration?.configured && !!integration.enabled

  const mutation = useMutation({
    mutationFn: (address: string) => sendPlatformEmailTest(address),
    onSuccess: (outcome) => {
      setResult(outcome)
      setDeliveredAt(
        outcome.availability.last_success_at ?? new Date().toISOString(),
      )
      void queryClient.invalidateQueries({ queryKey: ['platform', 'email-integration'] })
    },
    onError: (err) => {
      setDialogError(err)
    },
  })

  const handleSend = () => {
    clearDialogError()
    const address = recipient.trim()
    if (!EMAIL_PATTERN.test(address)) {
      setRecipientError(t('platformEmail.test.invalidRecipient'))
      return
    }
    setRecipientError(null)
    setResult(null)
    mutation.mutate(address)
  }

  const senderDisplay =
    integration?.sender_name && integration.sender_address
      ? `${integration.sender_name} <${integration.sender_address}>`
      : (integration?.sender_address ?? '—')
  const providerLabel = integration?.provider_family
    ? t(`platformEmail.providerFamilies.${integration.provider_family}`)
    : '—'

  const renderResult = () => {
    if (!result) return null
    switch (result.status) {
      case 'sent':
        return (
          <Alert severity="success">
            <strong>{t('platformEmail.test.sentTitle')}</strong>
            <div>
              {t('platformEmail.test.sentBody', {
                recipient: recipient.trim(),
                time: deliveredAt ? new Date(deliveredAt).toLocaleString() : '—',
              })}
            </div>
          </Alert>
        )
      case 'unconfirmed':
        return (
          <Alert severity="warning">
            <strong>{t('platformEmail.test.unconfirmedTitle')}</strong>
            <div>{t('platformEmail.test.unconfirmedBody')}</div>
          </Alert>
        )
      case 'unavailable':
        return (
          <Alert severity="warning">
            <strong>{t('platformEmail.test.unavailableTitle')}</strong>
            <div>{t('platformEmail.test.unavailableBody')}</div>
          </Alert>
        )
      case 'failed':
      default:
        return (
          <Alert severity="error">
            <strong>{t('platformEmail.test.failedTitle')}</strong>
            <div>
              {t('platformEmail.test.failedBody', {
                reason: result.error ?? t('platformEmail.test.unknownReason'),
              })}
            </div>
          </Alert>
        )
    }
  }

  const resultAlert = renderResult()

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
      <DialogTitle>{t('platformEmail.test.title')}</DialogTitle>
      <DialogContent>
        {!!dialogError && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <Box mt={1}>
          <Typography variant="body2" color="text.secondary">
            {t('platformEmail.test.subtitle', {
              provider: providerLabel,
              sender: senderDisplay,
            })}
          </Typography>

          <Box
            display="grid"
            gridTemplateColumns={{ xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))' }}
            gap={2}
            mt={2}
          >
            <Box>
              <Typography variant="caption" color="text.secondary" display="block">
                {t('platformEmail.test.from')}
              </Typography>
              <span style={{ fontFamily: 'monospace' }}>{senderDisplay}</span>
            </Box>
            <Box>
              <Typography variant="caption" color="text.secondary" display="block">
                {t('platformEmail.test.provider')}
              </Typography>
              {providerLabel}
            </Box>
          </Box>

          {!canSend && (
            <Alert severity="warning" sx={{ mt: 2 }}>
              {t('platformEmail.test.requiresConfigured')}
            </Alert>
          )}

          <TextField
            label={t('platformEmail.test.recipient')}
            value={recipient}
            onChange={(e) => setRecipient(e.target.value)}
            type="email"
            error={!!recipientError}
            helperText={recipientError ?? t('platformEmail.test.recipientHelp')}
            fullWidth
            required
            sx={{ mt: 2 }}
            disabled={!canSend || mutation.isPending}
          />

          {resultAlert && <Box mt={2}>{resultAlert}</Box>}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button
          onClick={() => {
            onClose()
            clearDialogError()
          }}
        >
          {t('app.close')}
        </Button>
        <Button
          variant="contained"
          onClick={handleSend}
          disabled={!canSend || mutation.isPending}
        >
          {mutation.isPending
            ? t('platformEmail.test.sending')
            : result
              ? t('platformEmail.test.sendAgain')
              : t('platformEmail.test.send')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default TestSendDialog
