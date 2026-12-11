/**
 * EmailIntegrationDialog — create / edit the singleton platform email
 * integration.
 *
 * Provider-family selector (SMTP / SendGrid / Resend), sender identity and the
 * provider-specific fields the backend actually validates (SMTP relay
 * host/port/username/TLS; API-key families need no relay host).  The
 * credential field starts blank and communicates "stored — leave blank to
 * keep it" when a credential already exists; a blank value preserves it and a
 * typed value replaces it.
 *
 * Client-side validation mirrors the server rules.  Server field errors render
 * inline, and every API failure is surfaced with the house dialog error
 * standard (permission denial first in the content).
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
  FormControlLabel,
  MenuItem,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  extractPlatformEmailFieldErrors,
  PLATFORM_EMAIL_PROVIDER_SECRET_KEY,
  savePlatformEmailIntegration,
  type PlatformEmailIntegrationRead,
  type PlatformEmailIntegrationWrite,
  type PlatformEmailProviderFamily,
} from '../../api/platformEmailApi'

const PROVIDER_FAMILIES: PlatformEmailProviderFamily[] = ['smtp', 'sendgrid', 'resend']
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

type FieldErrors = Record<string, string>

interface EmailIntegrationDialogProps {
  open: boolean
  /** Current view (null when configuring for the first time). */
  integration: PlatformEmailIntegrationRead | null
  onClose: () => void
  onSaved?: (view: PlatformEmailIntegrationRead) => void
}

export function EmailIntegrationDialog({
  open,
  integration,
  onClose,
  onSaved,
}: EmailIntegrationDialogProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()

  const [providerFamily, setProviderFamily] = useState<PlatformEmailProviderFamily>('smtp')
  const [senderAddress, setSenderAddress] = useState('')
  const [senderName, setSenderName] = useState('')
  const [smtpHost, setSmtpHost] = useState('')
  const [smtpPort, setSmtpPort] = useState('')
  const [smtpUsername, setSmtpUsername] = useState('')
  const [useTls, setUseTls] = useState(true)
  const [credential, setCredential] = useState('')
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})

  const editing = !!integration?.configured

  useEffect(() => {
    if (!open) return
    clearDialogError()
    setFieldErrors({})
    setCredential('')
    if (integration?.configured) {
      setProviderFamily(integration.provider_family ?? 'smtp')
      setSenderAddress(integration.sender_address ?? '')
      setSenderName(integration.sender_name ?? '')
      setSmtpHost(integration.settings.smtp_host ?? '')
      setSmtpPort(integration.settings.smtp_port ?? '')
      setSmtpUsername(integration.settings.smtp_username ?? '')
      setUseTls((integration.settings.use_tls ?? 'true') !== 'false')
    } else {
      setProviderFamily('smtp')
      setSenderAddress('')
      setSenderName('')
      setSmtpHost('')
      setSmtpPort('')
      setSmtpUsername('')
      setUseTls(true)
    }
    // Re-seed only when the dialog transitions to open — a background refetch
    // of the integration must not clobber in-progress edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const credentialConfigured =
    integration?.secret_configured?.[PLATFORM_EMAIL_PROVIDER_SECRET_KEY[providerFamily]] ?? false

  const saveMutation = useMutation({
    mutationFn: (body: PlatformEmailIntegrationWrite) => savePlatformEmailIntegration(body),
    onSuccess: (view) => {
      void queryClient.invalidateQueries({ queryKey: ['platform', 'email-integration'] })
      onSaved?.(view)
      onClose()
    },
    onError: (err) => {
      setDialogError(err)
      setFieldErrors(extractPlatformEmailFieldErrors(err) ?? {})
    },
  })

  const validate = (): FieldErrors => {
    const errors: FieldErrors = {}
    const address = senderAddress.trim()
    if (!address) {
      errors.sender_address = t('platformEmail.edit.errors.senderAddressRequired')
    } else if (!EMAIL_PATTERN.test(address)) {
      errors.sender_address = t('platformEmail.edit.errors.senderAddressInvalid')
    }
    if (senderName.trim().length > 200) {
      errors.sender_name = t('platformEmail.edit.errors.senderNameTooLong')
    }
    if (providerFamily === 'smtp') {
      if (!smtpHost.trim()) errors.smtp_host = t('platformEmail.edit.errors.relayHostRequired')
      const port = smtpPort.trim()
      if (!port) {
        errors.smtp_port = t('platformEmail.edit.errors.portRequired')
      } else if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
        errors.smtp_port = t('platformEmail.edit.errors.portRange')
      }
      if (!smtpUsername.trim()) {
        errors.smtp_username = t('platformEmail.edit.errors.relayUsernameRequired')
      }
    }
    if (!credential.trim() && !credentialConfigured) {
      errors.credential = t('platformEmail.edit.errors.credentialRequired')
    }
    return errors
  }

  const handleSave = () => {
    clearDialogError()
    const errors = validate()
    setFieldErrors(errors)
    if (Object.keys(errors).length > 0) return

    const settings: Record<string, string> =
      providerFamily === 'smtp'
        ? {
            smtp_host: smtpHost.trim(),
            smtp_port: smtpPort.trim(),
            smtp_username: smtpUsername.trim(),
            use_tls: useTls ? 'true' : 'false',
          }
        : {}

    saveMutation.mutate({
      // A first configuration is enabled by default; editing preserves the
      // current operator switch.  (The not-configured view reports
      // ``enabled: false``, which must not disable a brand-new integration.)
      enabled: editing ? (integration?.enabled ?? true) : true,
      provider_family: providerFamily,
      sender_address: senderAddress.trim(),
      sender_name: senderName.trim() || null,
      settings,
      credential: credential.trim() || null,
    })
  }

  const credentialLabel =
    providerFamily === 'smtp'
      ? t('platformEmail.edit.relayPassword')
      : t('platformEmail.edit.apiKey')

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
        {editing ? t('platformEmail.edit.titleEdit') : t('platformEmail.edit.titleCreate')}
      </DialogTitle>
      <DialogContent>
        {!!dialogError && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <Stack spacing={2} mt={1}>
          <Typography variant="body2" color="text.secondary">
            {t('platformEmail.edit.subtitle')}
          </Typography>

          <TextField
            select
            label={t('platformEmail.edit.providerFamily')}
            value={providerFamily}
            onChange={(e) => {
              setProviderFamily(e.target.value as PlatformEmailProviderFamily)
              setFieldErrors({})
              setCredential('')
            }}
            helperText={t('platformEmail.edit.providerFamilyHelp')}
            fullWidth
          >
            {PROVIDER_FAMILIES.map((family) => (
              <MenuItem key={family} value={family}>
                {t(`platformEmail.providerFamilies.${family}`)}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            label={t('platformEmail.edit.senderAddress')}
            value={senderAddress}
            onChange={(e) => setSenderAddress(e.target.value)}
            error={!!fieldErrors.sender_address}
            helperText={
              fieldErrors.sender_address ?? t('platformEmail.edit.senderAddressHelp')
            }
            placeholder={t('platformEmail.edit.senderAddressPlaceholder')}
            type="email"
            required
            fullWidth
          />

          <TextField
            label={t('platformEmail.edit.senderName')}
            value={senderName}
            onChange={(e) => setSenderName(e.target.value)}
            error={!!fieldErrors.sender_name}
            helperText={fieldErrors.sender_name}
            placeholder={t('platformEmail.edit.senderNamePlaceholder')}
            fullWidth
          />

          {providerFamily === 'smtp' ? (
            <>
              <Box display="flex" gap={2}>
                <TextField
                  label={t('platformEmail.edit.relayHost')}
                  value={smtpHost}
                  onChange={(e) => setSmtpHost(e.target.value)}
                  error={!!fieldErrors.smtp_host}
                  helperText={fieldErrors.smtp_host}
                  placeholder={t('platformEmail.edit.relayHostPlaceholder')}
                  required
                  fullWidth
                />
                <TextField
                  label={t('platformEmail.edit.relayPort')}
                  value={smtpPort}
                  onChange={(e) => setSmtpPort(e.target.value)}
                  error={!!fieldErrors.smtp_port}
                  helperText={fieldErrors.smtp_port}
                  placeholder={t('platformEmail.edit.relayPortPlaceholder')}
                  required
                  sx={{ maxWidth: 160 }}
                />
              </Box>
              <TextField
                label={t('platformEmail.edit.relayUsername')}
                value={smtpUsername}
                onChange={(e) => setSmtpUsername(e.target.value)}
                error={!!fieldErrors.smtp_username}
                helperText={fieldErrors.smtp_username}
                placeholder={t('platformEmail.edit.relayUsernamePlaceholder')}
                required
                fullWidth
              />
              <FormControlLabel
                control={
                  <Switch checked={useTls} onChange={(e) => setUseTls(e.target.checked)} />
                }
                label={t('platformEmail.edit.requireTls')}
              />
            </>
          ) : (
            <Alert severity="info">
              <strong>{t('platformEmail.edit.apiKeyProviderTitle')}</strong>
              <div>{t('platformEmail.edit.apiKeyProviderBody')}</div>
            </Alert>
          )}

          <TextField
            label={credentialLabel}
            value={credential}
            onChange={(e) => setCredential(e.target.value)}
            error={!!fieldErrors.credential}
            helperText={
              fieldErrors.credential ??
              (credentialConfigured
                ? t('platformEmail.edit.credentialKeepHint')
                : t('platformEmail.edit.credentialFirstHint'))
            }
            type="password"
            placeholder={
              credentialConfigured
                ? t('platformEmail.edit.credentialKeepPlaceholder')
                : t('platformEmail.edit.credentialPlaceholder')
            }
            autoComplete="new-password"
            required={!credentialConfigured}
            fullWidth
          />

          <Alert severity="info">
            <strong>{t('platformEmail.edit.credentialNeverEchoedTitle')}</strong>
            <div>{t('platformEmail.edit.credentialNeverEchoedBody')}</div>
          </Alert>
        </Stack>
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
        <Button variant="contained" onClick={handleSave} disabled={saveMutation.isPending}>
          {saveMutation.isPending
            ? t('app.saving')
            : editing
              ? t('platformEmail.edit.saveChanges')
              : t('platformEmail.edit.save')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default EmailIntegrationDialog
