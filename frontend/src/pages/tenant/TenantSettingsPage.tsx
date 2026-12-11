/**
 * TenantSettingsPage — tenant admin settings for THEIR tenant: alias
 * (name, root-only editing), admin contact, onboarding state, and the
 * license & usage panel (Phase 10).  Scoped to tenant::settings; the
 * backend rejects access to any other tenant (fail-closed).  The tenant
 * address (slug) is shown read-only — it is the immutable unique
 * address and no endpoint accepts changes.
 */
import { useState, useEffect } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  TextField,
  Typography,
} from '@mui/material'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import { LicenseUsagePanel } from '../../components/tenant/LicenseUsagePanel'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  getTenantSettings,
  updateTenantSettings,
  type TenantSettings,
} from '../../api/tenantApi'

export function TenantSettingsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const [name, setName] = useState('')
  const [contactName, setContactName] = useState('')
  const [contactEmail, setContactEmail] = useState('')
  const [resumeTtlMinutes, setResumeTtlMinutes] = useState('1440')
  const [saved, setSaved] = useState(false)
  const [initialized, setInitialized] = useState(false)

  const settingsQuery = useQuery({
    queryKey: ['tenant', 'settings'],
    queryFn: getTenantSettings,
  })

  const settings: TenantSettings | undefined = settingsQuery.data
  const isRoot = settings?.is_root ?? false

  useEffect(() => {
    if (settings && !initialized) {
      setName(settings.name)
      setContactName(settings.admin_contact_name ?? '')
      setContactEmail(settings.admin_contact_email ?? '')
      setResumeTtlMinutes(
        String(
          Math.max(
            1,
            Math.round((settings.conversation_turn_resume_ttl_seconds ?? 86400) / 60),
          ),
        ),
      )
      setInitialized(true)
    }
  }, [settings, initialized])

  const saveMutation = useMutation({
    mutationFn: () =>
      updateTenantSettings({
        name: name.trim(),
        admin_contact_name: contactName.trim() || null,
        admin_contact_email: contactEmail.trim() || null,
        conversation_turn_resume_ttl_seconds: Math.max(
          30,
          Math.round(
            (Number.isFinite(Number(resumeTtlMinutes)) && Number(resumeTtlMinutes) >= 1
              ? Number(resumeTtlMinutes)
              : 1440) * 60,
          ),
        ),
      }),
    onSuccess: () => {
      setSaved(true)
      void queryClient.invalidateQueries({ queryKey: ['tenant', 'settings'] })
    },
    onError: (err) => setDialogError(err),
  })

  if (settingsQuery.isLoading) {
    return (
      <Box p={3} textAlign="center">
        <CircularProgress />
      </Box>
    )
  }

  return (
    <Box p={3} maxWidth={720}>
      <Typography variant="h5" mb={2}>
        {t('tenant.settings.title')}
      </Typography>

      {saved && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setSaved(false)}>
          {t('tenant.settings.saved')}
        </Alert>
      )}
      {dialogError != null && (
        <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
      )}

      <Card>
        <CardContent>
          <Box display="flex" alignItems="center" mb={2} gap={1} flexWrap="wrap">
            <Typography variant="h6">{settings?.name}</Typography>
            {isRoot && (
              <Chip size="small" color="primary" label={t('tenant.settings.root')} />
            )}
            {settings?.is_onboarded ? (
              <Chip size="small" color="success" label={t('tenant.settings.onboarded')} />
            ) : (
              <Chip size="small" color="warning" label={t('tenant.settings.pendingOnboarding')} />
            )}
            <HelpPopover
              ariaLabel={t('common.help')}
              title={t('tenant.settings.title')}
              testId="tenant-settings-help"
            >
              <Typography component="p" variant="body2">
                {t('tenant.settings.nameRootHint')}
              </Typography>
              <Typography component="p" variant="body2">
                {t('tenant.settings.nameRootOnly')}
              </Typography>
              <Typography component="p" variant="body2">
                {t('tenant.settings.aliasLockedNote')}
              </Typography>
              <Typography component="p" variant="body2">
                {t('tenant.settings.addressImmutable')}
              </Typography>
              <Typography component="p" variant="body2">
                {t('tenant.settings.resumeWindowHint')}
              </Typography>
            </HelpPopover>
          </Box>
          {/* Alias (name) — root-only editing; others see it disabled */}
          <TextField
            label={t('tenant.settings.name')}
            value={name}
            onChange={(e) => setName(e.target.value)}
            fullWidth
            margin="normal"
            disabled={!isRoot}
            data-testid="tenant-settings-name"
          />
          {/* Tenant address — immutable, shown read-only */}
          <TextField
            label={t('tenant.settings.address')}
            value={`/${settings?.slug ?? ''}`}
            fullWidth
            margin="normal"
            disabled
            data-testid="tenant-settings-slug"
          />
          <TextField
            label={t('tenant.settings.contactName')}
            value={contactName}
            onChange={(e) => setContactName(e.target.value)}
            fullWidth
            margin="normal"
          />
          <TextField
            label={t('tenant.settings.contactEmail')}
            value={contactEmail}
            onChange={(e) => setContactEmail(e.target.value)}
            fullWidth
            margin="normal"
            type="email"
          />
          <TextField
            label={t('tenant.settings.resumeWindow')}
            value={resumeTtlMinutes}
            onChange={(e) => setResumeTtlMinutes(e.target.value)}
            fullWidth
            margin="normal"
            type="number"
            inputProps={{ min: 1, step: 1 }}
            data-testid="tenant-settings-resume-ttl"
          />
          <Box mt={2}>
            <Button
              variant="contained"
              disabled={saveMutation.isPending || !name.trim() || !(Number(resumeTtlMinutes) >= 1)}
              onClick={() => {
                clearDialogError()
                setSaved(false)
                saveMutation.mutate()
              }}
            >
              {t('app.save')}
            </Button>
          </Box>
        </CardContent>
      </Card>

      <LicenseUsagePanel />
    </Box>
  )
}
