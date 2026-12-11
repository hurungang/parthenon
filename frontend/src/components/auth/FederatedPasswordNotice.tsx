/**
 * FederatedPasswordNotice — the shared "your password is managed by your
 * identity provider" surface.
 *
 * Used by the forgot-password page (request path), the reset-password page
 * (link redemption refused) and the change-password page (federated session).
 * It explains that Parthenon holds no credential for provider-owned accounts,
 * names the provider when known, and offers the "go to your identity provider"
 * action. All copy goes through `t()`.
 */
import { Alert, Box, Button, Typography } from '@mui/material'
import OpenInNewIcon from '@mui/icons-material/OpenInNew'
import { useTranslation } from 'react-i18next'

type FederatedPasswordNoticeMode = 'request' | 'reset' | 'change'

interface FederatedPasswordNoticeProps {
  /** Which surface reached this state (selects the lead sentence). */
  mode: FederatedPasswordNoticeMode
  /** Provider display name when known; never required. */
  providerName?: string | null
  /** Start the OIDC redirect. Omit to hide the provider action. */
  onGoToProvider?: () => void
  /** Return to the sign-in page. */
  onBackToSignIn?: () => void
  testId?: string
}

export function FederatedPasswordNotice({
  mode,
  providerName,
  onGoToProvider,
  onBackToSignIn,
  testId = 'federated-password-notice',
}: FederatedPasswordNoticeProps) {
  const { t } = useTranslation()
  const provider = providerName?.trim() || t('passwordReset.federated.providerFallback')

  return (
    <Box data-testid={testId} sx={{ textAlign: 'left' }}>
      <Typography variant="h6" fontWeight={700} textAlign="center" gutterBottom>
        {t('passwordReset.federated.title')}
      </Typography>
      <Typography
        variant="body2"
        color="text.secondary"
        textAlign="center"
        sx={{ mb: 2 }}
      >
        {t(`passwordReset.federated.${mode}Body`, { provider })}
      </Typography>

      <Alert severity="info" sx={{ mb: 2 }}>
        <strong>{t('passwordReset.federated.nothingToChangeTitle')}</strong>
        <div>{t('passwordReset.federated.nothingToChangeBody', { provider })}</div>
      </Alert>

      <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
        {t('passwordReset.federated.howToChange')}
      </Typography>
      <Box component="ol" sx={{ pl: 3, m: 0, mb: 3 }}>
        <Typography component="li" variant="body2" sx={{ mb: 0.5 }}>
          {t('passwordReset.federated.step1', { provider })}
        </Typography>
        <Typography component="li" variant="body2" sx={{ mb: 0.5 }}>
          {t('passwordReset.federated.step2')}
        </Typography>
        <Typography component="li" variant="body2">
          {t('passwordReset.federated.step3')}
        </Typography>
      </Box>

      {onGoToProvider && (
        <Button
          variant="contained"
          fullWidth
          onClick={onGoToProvider}
          startIcon={<OpenInNewIcon />}
          data-testid="federated-go-to-provider"
        >
          {t('passwordReset.federated.goToProvider')}
        </Button>
      )}
      {onBackToSignIn && (
        <Button fullWidth sx={{ mt: onGoToProvider ? 1 : 0 }} onClick={onBackToSignIn}>
          {t('passwordReset.federated.backToSignIn')}
        </Button>
      )}
    </Box>
  )
}

export type { FederatedPasswordNoticeMode }
export default FederatedPasswordNotice
