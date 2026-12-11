/**
 * AccountSettingsPage — the verified-only account view (`/account`).
 *
 * Only reachable by a signed-in session, and — for platform-issued accounts —
 * a session can only exist once the address is verified, so this page has **no
 * verification prompt, dismiss control or banner**. It shows the account card
 * (name, role, email, verified badge and verified-on time) for a verified
 * account, and reports provider-owned for federated accounts.
 *
 * Server state comes from the authenticated verification-status read via React
 * Query (`['account','email-verification']`); nothing is written here.
 */
import { Link as RouterLink } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Container,
  Divider,
  Paper,
  Typography,
} from '@mui/material'
import VerifiedIcon from '@mui/icons-material/Verified'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { getEmailVerificationStatus } from '../../api/verificationApi'
import { useAuthStore } from '../../stores/authStore'

/** React Query key for the signed-in account's verification status. */
export const ACCOUNT_VERIFICATION_QUERY_KEY = ['account', 'email-verification'] as const

/** Locale-aware rendering of the verified timestamp (falls back to raw). */
function formatVerifiedAt(value: string | null, locale: string): string {
  if (!value) return ''
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleString(locale)
}

export function AccountSettingsPage() {
  const { t, i18n } = useTranslation()
  const { claims, activeTenant } = useAuthStore()

  const { data, isLoading, isError } = useQuery({
    queryKey: ACCOUNT_VERIFICATION_QUERY_KEY,
    queryFn: getEmailVerificationStatus,
    retry: false,
  })

  const role = claims?.platform_role ?? activeTenant?.role ?? null
  const displayedEmail = data?.email ?? claims?.email ?? ''
  const displayName = claims?.name ?? claims?.preferred_username ?? displayedEmail
  const providerOwned = data?.provider_owned === true
  const verified = data?.email_status === 'verified'

  return (
    <Container maxWidth="md" sx={{ py: 4 }} data-testid="account-settings-page">
      <Box sx={{ mb: 3 }}>
        <Typography variant="h4" fontWeight={700}>
          {t('account.title')}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {t('account.subtitle')}
        </Typography>
      </Box>

      {isLoading && (
        <Box textAlign="center" py={4}>
          <CircularProgress aria-label={t('app.loading')} />
        </Box>
      )}

      {isError && (
        <Alert severity="warning" sx={{ mb: 3 }}>
          {t('account.statusUnavailable')}
        </Alert>
      )}

      <Paper elevation={1} sx={{ p: 3 }}>
        <Box
          display="flex"
          alignItems="flex-start"
          justifyContent="space-between"
          gap={2}
          mb={2}
        >
          <Box>
            <Typography variant="h6" fontWeight={700}>
              {t('account.card.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {t('account.card.subtitle')}
            </Typography>
          </Box>
          {providerOwned ? (
            <Chip
              size="small"
              label={t('account.providerOwned')}
              data-testid="account-provider-owned"
            />
          ) : (
            verified && (
              <Chip
                size="small"
                color="success"
                icon={<VerifiedIcon />}
                label={t('account.verified')}
                data-testid="account-verified-badge"
              />
            )
          )}
        </Box>

        <Divider sx={{ mb: 2 }} />

        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', sm: '180px 1fr' },
            rowGap: 1.5,
            columnGap: 2,
          }}
        >
          <Typography variant="body2" color="text.secondary">
            {t('account.name')}
          </Typography>
          <Typography variant="body2" data-testid="account-name">
            {displayName}
          </Typography>

          <Typography variant="body2" color="text.secondary">
            {t('account.role')}
          </Typography>
          <Typography variant="body2" data-testid="account-role">
            {role ? t(`auth.tenantPicker.role.${role}`) : t('account.roleUnknown')}
          </Typography>

          <Typography variant="body2" color="text.secondary">
            {t('account.email')}
          </Typography>
          <Typography
            variant="body2"
            data-testid="account-email"
            sx={{ fontFamily: 'monospace' }}
          >
            {displayedEmail || t('account.emailUnknown')}
          </Typography>

          {!providerOwned && (
            <>
              <Typography variant="body2" color="text.secondary">
                {t('account.verifiedOn')}
              </Typography>
              <Typography variant="body2" data-testid="account-verified-at">
                {data?.email_verified_at
                  ? formatVerifiedAt(data.email_verified_at, i18n.language)
                  : t('account.verifiedAtUnknown')}
              </Typography>
            </>
          )}
        </Box>

        <Divider sx={{ my: 2 }} />

        <Typography variant="caption" color="text.secondary" component="p">
          {t('account.verificationIsOneTime')}
        </Typography>
      </Paper>

      {providerOwned ? (
        <Alert severity="info" sx={{ mt: 3 }}>
          <strong>{t('account.providerOwnedTitle')}</strong>
          <div>{t('account.providerOwnedBody')}</div>
        </Alert>
      ) : (
        <Alert severity="success" sx={{ mt: 3 }}>
          <strong>{t('account.verifiedNotice.title')}</strong>
          <div>{t('account.verifiedNotice.body')}</div>
        </Alert>
      )}

      <Box sx={{ mt: 3 }}>
        <Button component={RouterLink} to="/dashboard" size="small">
          {t('account.backToDashboard')}
        </Button>
      </Box>
    </Container>
  )
}

export default AccountSettingsPage
