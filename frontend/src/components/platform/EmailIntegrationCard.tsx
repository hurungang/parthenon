/**
 * EmailIntegrationCard — the platform settings surface for the singleton
 * platform email sender.
 *
 * Mirrors the approved prototype: provider family, sender identity, a
 * credential **configured** chip, the derived availability with its four
 * states and explanatory line (last success / last failure + reason /
 * saved-but-unproven / switched off), and the action set appropriate to the
 * current state.  The not-configured variant renders when no integration
 * exists.
 *
 * The card never renders a credential field, value, fragment or length — the
 * view it receives only carries configured indicators.
 */
import type { ReactNode } from 'react'
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  Stack,
  Typography,
} from '@mui/material'
import type { ChipProps } from '@mui/material'
import MailOutlineIcon from '@mui/icons-material/MailOutline'
import { useTranslation } from 'react-i18next'
import { HelpPopover } from '../common/HelpPopover'
import {
  isPlatformEmailCredentialConfigured,
  type PlatformEmailAvailability,
  type PlatformEmailIntegrationRead,
} from '../../api/platformEmailApi'

interface EmailIntegrationCardProps {
  integration: PlatformEmailIntegrationRead | null | undefined
  loading?: boolean
  onEdit: () => void
  onTest: () => void
  onDisable: () => void
  onEnable: () => void
  onRemove: () => void
  enablePending?: boolean
}

const AVAILABILITY_COLOR: Record<PlatformEmailAvailability, ChipProps['color']> = {
  not_configured: 'default',
  configured_unverified: 'warning',
  working: 'success',
  failing: 'error',
}

function formatTime(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : '—'
}

function availabilityNoteKey(status: PlatformEmailAvailability, enabled: boolean): string {
  if (!enabled) return 'platformEmail.card.availabilityNotes.disabled'
  switch (status) {
    case 'working':
      return 'platformEmail.card.availabilityNotes.working'
    case 'failing':
      return 'platformEmail.card.availabilityNotes.failing'
    case 'configured_unverified':
      return 'platformEmail.card.availabilityNotes.unproven'
    case 'not_configured':
      return 'platformEmail.card.availabilityNotes.disabled'
  }
}

function KeyValue({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Box>
      <Typography variant="caption" color="text.secondary" display="block">
        {label}
      </Typography>
      <Box sx={{ fontSize: '0.9rem' }}>{children}</Box>
    </Box>
  )
}

export function EmailIntegrationCard({
  integration,
  loading = false,
  onEdit,
  onTest,
  onDisable,
  onEnable,
  onRemove,
  enablePending = false,
}: EmailIntegrationCardProps) {
  const { t } = useTranslation()

  if (loading) {
    return (
      <Card>
        <CardContent sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
          <CircularProgress size={24} />
          <Typography variant="body2" color="text.secondary">
            {t('app.loading')}
          </Typography>
        </CardContent>
      </Card>
    )
  }

  const configured = integration?.configured ?? false
  const enabled = integration?.enabled ?? false
  const availability: PlatformEmailAvailability =
    integration?.availability?.status ?? 'not_configured'
  const providerFamily = integration?.provider_family ?? null
  const credentialConfigured = isPlatformEmailCredentialConfigured(integration)
  const registrationClosed = availability === 'not_configured' || availability === 'failing'

  // Long-form explanation lives in the `?` popover; the card keeps the
  // availability chip, the state title and the actions inline.
  const helpContent = (
    <>
      <Typography component="p" variant="body2">
        {t('platformEmail.card.subtitle')}
      </Typography>
      {configured ? (
        <Typography
          component="p"
          variant="body2"
          data-testid="email-integration-state-body"
        >
          {!enabled
            ? t('platformEmail.card.stateDisabledBody')
            : availability === 'working'
              ? t('platformEmail.card.stateWorkingBody')
              : availability === 'failing'
                ? t('platformEmail.card.stateFailingBody', {
                    reason:
                      integration?.availability?.last_failure_reason ??
                      t('platformEmail.test.unknownReason'),
                  })
                : t('platformEmail.card.stateUnprovenBody')}
        </Typography>
      ) : (
        <>
          <Typography component="p" variant="body2">
            {t('platformEmail.card.notConfiguredBody')}
          </Typography>
          <Typography
            component="p"
            variant="body2"
            fontWeight={600}
            color="text.primary"
          >
            {t('platformEmail.card.visitorHeading')}
          </Typography>
          <Typography component="p" variant="body2">
            {t('platformEmail.card.visitorBody')}
          </Typography>
        </>
      )}
      <Typography component="p" variant="body2">
        {t('platformEmail.card.independentNote')}
      </Typography>
    </>
  )

  const header = (
    <Box display="flex" alignItems="flex-start" justifyContent="space-between" gap={2}>
      <Box display="flex" gap={1.5} alignItems="flex-start">
        <MailOutlineIcon color="action" />
        <Box display="flex" alignItems="center" gap={0.5}>
          <Typography variant="h6">{t('platformEmail.card.title')}</Typography>
          <HelpPopover
            ariaLabel={t('common.help')}
            title={t('platformEmail.card.helpTitle')}
            testId="email-integration-help"
          >
            {helpContent}
          </HelpPopover>
        </Box>
      </Box>
      <Chip
        size="small"
        label={t(`platformEmail.availability.${availability}`)}
        color={AVAILABILITY_COLOR[availability]}
      />
    </Box>
  )

  // ── Not configured ────────────────────────────────────────────────────────
  if (!configured) {
    return (
      <Card>
        <CardContent>
          {header}
          <Box mt={3} textAlign="center" maxWidth={640} mx="auto">
            <Typography variant="subtitle1" fontWeight={600} gutterBottom>
              {t('platformEmail.card.notConfiguredTitle')}
            </Typography>
            <Button variant="contained" onClick={onEdit}>
              {t('platformEmail.card.configure')}
            </Button>
          </Box>
          <Typography variant="caption" color="text.secondary" display="block" mt={2}>
            {t('platformEmail.card.registrationClosed')}
          </Typography>
        </CardContent>
      </Card>
    )
  }

  // ── Configured ────────────────────────────────────────────────────────────
  const senderDisplay =
    integration?.sender_name && integration.sender_address
      ? `${integration.sender_name} <${integration.sender_address}>`
      : (integration?.sender_address ?? '—')

  const stateBanner = () => {
    if (!enabled) {
      return (
        <Alert severity="warning">
          <strong>{t('platformEmail.card.stateDisabledTitle')}</strong>
        </Alert>
      )
    }
    switch (availability) {
      case 'working':
        return (
          <Alert severity="success">
            <strong>{t('platformEmail.card.stateWorkingTitle')}</strong>
          </Alert>
        )
      case 'failing':
        return (
          <Alert severity="error">
            <strong>{t('platformEmail.card.stateFailingTitle')}</strong>
          </Alert>
        )
      case 'configured_unverified':
      case 'not_configured':
      default:
        return (
          <Alert severity="warning">
            <strong>{t('platformEmail.card.stateUnprovenTitle')}</strong>
          </Alert>
        )
    }
  }

  return (
    <Card>
      <CardContent>
        {header}

        <Box
          display="grid"
          gridTemplateColumns={{ xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))' }}
          gap={2}
          mt={3}
        >
          <KeyValue label={t('platformEmail.card.providerFamily')}>
            {providerFamily
              ? t(`platformEmail.providerFamilies.${providerFamily}`)
              : '—'}
          </KeyValue>
          <KeyValue label={t('platformEmail.card.senderAddress')}>
            <span style={{ fontFamily: 'monospace' }}>{senderDisplay}</span>
          </KeyValue>
          <KeyValue label={t('platformEmail.card.credential')}>
            <Chip
              size="small"
              label={
                credentialConfigured
                  ? t('platformEmail.card.credentialConfigured')
                  : t('platformEmail.card.credentialNotConfigured')
              }
              color={credentialConfigured ? 'info' : 'default'}
            />
          </KeyValue>
          <KeyValue label={t('platformEmail.card.lastTest')}>
            {formatTime(integration?.last_tested_at)}
          </KeyValue>
          <Box sx={{ gridColumn: { xs: 'auto', sm: '1 / -1' } }}>
            <KeyValue label={t('platformEmail.card.availability')}>
              <Box display="flex" alignItems="center" gap={1.5} flexWrap="wrap">
                <Chip
                  size="small"
                  label={t(`platformEmail.availability.${availability}`)}
                  color={AVAILABILITY_COLOR[availability]}
                />
                <Typography variant="caption" color="text.secondary">
                  {t(availabilityNoteKey(availability, enabled), {
                    time: formatTime(
                      availability === 'failing'
                        ? integration?.availability?.last_failure_at
                        : integration?.availability?.last_success_at,
                    ),
                  })}
                </Typography>
              </Box>
            </KeyValue>
          </Box>
        </Box>

        <Box mt={2}>{stateBanner()}</Box>

        {registrationClosed && (
          <Typography variant="caption" color="text.secondary" display="block" mt={1}>
            {t('platformEmail.card.registrationClosed')}
          </Typography>
        )}

        <Stack direction="row" spacing={1} mt={2.5} sx={{ flexWrap: 'wrap' }} useFlexGap>
          {enabled ? (
            <>
              <Button variant="contained" onClick={onEdit}>
                {t('platformEmail.card.actionEdit')}
              </Button>
              <Button variant="outlined" onClick={onTest}>
                {t('platformEmail.card.actionTestSend')}
              </Button>
              <Box flex={1} />
              <Button color="inherit" onClick={onDisable}>
                {t('platformEmail.card.actionDisable')}
              </Button>
              <Button color="error" onClick={onRemove}>
                {t('platformEmail.card.actionRemove')}
              </Button>
            </>
          ) : (
            <>
              <Button variant="contained" onClick={onEnable} disabled={enablePending}>
                {t('platformEmail.card.actionEnable')}
              </Button>
              <Button variant="outlined" onClick={onEdit}>
                {t('platformEmail.card.actionEdit')}
              </Button>
              <Box flex={1} />
              <Button color="error" onClick={onRemove}>
                {t('platformEmail.card.actionRemove')}
              </Button>
            </>
          )}
        </Stack>

        <Typography variant="caption" color="text.secondary" display="block" mt={2}>
          {t('platformEmail.card.footerCredentialNote')}
        </Typography>
      </CardContent>
    </Card>
  )
}

export default EmailIntegrationCard
