/**
 * ForgotPasswordPage — the public reset entry point (`/forgot-password`).
 *
 * One request form and a set of honest end states:
 *
 *  - **form**          — email + a single primary action; the deployment-level
 *    availability notice is rendered above it when reset mail cannot be sent.
 *  - **confirmation**  — the neutral acknowledgement. It is byte-identical for
 *    a known account, an unknown address and a silently account-throttled
 *    request, so it can never enumerate accounts.
 *  - **unavailable**   — the capability probe or the request response reports
 *    that account-lifecycle email is unavailable; no "sent" claim is made.
 *  - **throttled**     — a visible per-source `429` with its retry hint.
 *  - **federated**     — the one deliberate disclosure: the address belongs to
 *    a provider-owned account, so the user is routed to the identity provider.
 *
 * No token, no session and no address-specific outcome are stored here.
 */
import { useEffect, useState } from 'react'
import { Link as RouterLink, useNavigate } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  Container,
  Paper,
  TextField,
  Typography,
} from '@mui/material'
import MailOutlineIcon from '@mui/icons-material/MailOutline'
import { useTranslation } from 'react-i18next'
import { useQuery } from '@tanstack/react-query'
import {
  extractPasswordApiError,
  getPasswordResetCapability,
  requestPasswordReset,
  PASSWORD_RESET_CAPABILITY_QUERY_KEY,
  type PasswordResetRequestResult,
} from '../../api/passwordResetApi'
import { PlatformEmailAvailabilityNotice } from '../../components/email/PlatformEmailAvailabilityNotice'
import { FederatedPasswordNotice } from '../../components/auth/FederatedPasswordNotice'
import { useAuthStore } from '../../stores/authStore'

const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

type ForgotPhase = 'form' | 'confirmation' | 'unavailable' | 'throttled' | 'federated'

export function ForgotPasswordPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { login, availableProviders } = useAuthStore()

  const [email, setEmail] = useState('')
  const [emailError, setEmailError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [phase, setPhase] = useState<ForgotPhase>('form')
  const [acknowledgement, setAcknowledgement] = useState<PasswordResetRequestResult | null>(null)
  const [retryAfterSeconds, setRetryAfterSeconds] = useState(0)

  // Public, account-free availability probe: one deployment-level fact for every
  // visitor. A probe failure leaves the form usable — the request response is
  // still authoritative about what actually happened.
  const { data: capability } = useQuery({
    queryKey: PASSWORD_RESET_CAPABILITY_QUERY_KEY,
    queryFn: getPasswordResetCapability,
    retry: false,
    staleTime: 60_000,
  })
  const capabilityUnavailable = capability !== undefined && !capability.email_available

  // Provider display name is used only for copy; never required.
  const userProvider = availableProviders?.find((p) => p.scope === 'user' && p.isEnabled)
  const providerName = userProvider?.displayName ?? null

  // Throttle countdown (1s). Cleared at zero; the server stays authoritative.
  const cooldownActive = retryAfterSeconds > 0
  useEffect(() => {
    if (!cooldownActive) return
    const timer = setInterval(() => {
      setRetryAfterSeconds((current) => (current <= 1 ? 0 : current - 1))
    }, 1000)
    return () => clearInterval(timer)
  }, [cooldownActive])

  const submit = async () => {
    const normalized = email.trim().toLowerCase()
    if (!EMAIL_PATTERN.test(normalized)) {
      setEmailError(t('passwordReset.request.emailError'))
      return
    }
    setEmailError(null)
    setSubmitting(true)
    try {
      const result = await requestPasswordReset(normalized)
      setAcknowledgement(result)
      if (result.status === 'use_identity_provider') {
        setPhase('federated')
      } else if (result.email_available) {
        setPhase('confirmation')
      } else {
        setPhase('unavailable')
      }
    } catch (err) {
      const detail = extractPasswordApiError(err)
      if (detail?.code === 'invalid_email') {
        setEmailError(t('passwordReset.errors.invalidEmail'))
      } else if (detail?.code === 'source_throttled') {
        setRetryAfterSeconds(detail.retryAfterSeconds ?? 60)
        setPhase('throttled')
      } else {
        setEmailError(t('passwordReset.errors.generic'))
      }
    } finally {
      setSubmitting(false)
    }
  }

  const handleUseDifferentAddress = () => {
    setPhase('form')
    setAcknowledgement(null)
    setEmailError(null)
  }

  const goToProvider = () => {
    void login()
  }

  const backToSignIn = () => navigate('/login')

  const ttlMinutes =
    acknowledgement?.reset_link_ttl_minutes ?? capability?.reset_link_ttl_minutes ?? 30

  return (
    <Container maxWidth="sm" sx={{ mt: 8, mb: 8 }}>
      <Paper elevation={3} sx={{ p: 5 }} data-testid="forgot-password-page">
        {phase === 'form' && (
          <Box data-testid="forgot-password-form">
            <Button
              component={RouterLink}
              to="/login"
              size="small"
              sx={{ mb: 2 }}
              data-testid="forgot-back-to-sign-in"
            >
              {t('passwordReset.backToSignIn')}
            </Button>
            <Box textAlign="center" mb={2}>
              <MailOutlineIcon color="primary" sx={{ fontSize: 44, mb: 1 }} />
              <Typography variant="h4" fontWeight={700} gutterBottom>
                {t('passwordReset.request.title')}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {t('passwordReset.request.subtitle')}
              </Typography>
            </Box>

            {capabilityUnavailable && capability && (
              <PlatformEmailAvailabilityNotice
                availability={capability.email_status}
                context="password_reset"
                sx={{ mb: 2, textAlign: 'left' }}
              />
            )}

            {emailError && (
              <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
                {emailError}
              </Alert>
            )}

            <TextField
              label={t('passwordReset.request.emailLabel')}
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder={t('passwordReset.request.emailPlaceholder')}
              fullWidth
              margin="normal"
              autoComplete="email"
              autoFocus
              error={emailError !== null}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void submit()
              }}
              data-testid="forgot-email-input"
            />

            <Button
              variant="contained"
              fullWidth
              sx={{ mt: 2 }}
              disabled={submitting || email.trim() === ''}
              onClick={() => void submit()}
              data-testid="forgot-submit"
            >
              {submitting ? t('passwordReset.request.submitting') : t('passwordReset.request.submit')}
            </Button>

            <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 2 }}>
              {t('passwordReset.request.federatedHint')}
            </Typography>
          </Box>
        )}

        {phase === 'confirmation' && (
          <Box textAlign="center" data-testid="forgot-confirmation">
            <MailOutlineIcon color="success" sx={{ fontSize: 44, mb: 1 }} />
            <Typography variant="h4" fontWeight={700} gutterBottom>
              {t('passwordReset.confirmation.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {t('passwordReset.confirmation.body', { email: email.trim().toLowerCase() })}
            </Typography>
            <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1.5 }}>
              {t('passwordReset.confirmation.hint', { minutes: ttlMinutes })}
            </Typography>

            {emailError && (
              <Alert severity="error" sx={{ mt: 2, textAlign: 'left' }}>
                {emailError}
              </Alert>
            )}

            <Button
              variant="contained"
              fullWidth
              sx={{ mt: 3 }}
              disabled={submitting || retryAfterSeconds > 0}
              onClick={() => void submit()}
              data-testid="forgot-resend"
            >
              {retryAfterSeconds > 0
                ? t('passwordReset.throttled.button', { seconds: retryAfterSeconds })
                : t('passwordReset.confirmation.resend')}
            </Button>
            <Box sx={{ mt: 1.5, display: 'flex', gap: 1, justifyContent: 'center' }}>
              <Button size="small" onClick={handleUseDifferentAddress} data-testid="forgot-different-address">
                {t('passwordReset.confirmation.differentAddress')}
              </Button>
              <Button size="small" onClick={backToSignIn}>
                {t('passwordReset.backToSignIn')}
              </Button>
            </Box>
          </Box>
        )}

        {phase === 'unavailable' && (
          <Box data-testid="forgot-unavailable">
            <Typography variant="h5" fontWeight={700} textAlign="center" gutterBottom>
              {t('passwordReset.unavailable.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary" textAlign="center" sx={{ mb: 2 }}>
              {t('passwordReset.unavailable.subtitle')}
            </Typography>

            <PlatformEmailAvailabilityNotice
              availability={capability?.email_status ?? 'not_configured'}
              context="password_reset"
              sx={{ mb: 2, textAlign: 'left' }}
            />

            {emailError && (
              <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
                {emailError}
              </Alert>
            )}

            <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
              {t('passwordReset.unavailable.whatToDo')}
            </Typography>
            <Box component="ol" sx={{ pl: 3, m: 0, mb: 3 }}>
              <Typography component="li" variant="body2" sx={{ mb: 0.5 }}>
                {t('passwordReset.unavailable.step1')}
              </Typography>
              <Typography component="li" variant="body2" sx={{ mb: 0.5 }}>
                {t('passwordReset.unavailable.step2')}
              </Typography>
              <Typography component="li" variant="body2">
                {t('passwordReset.unavailable.step3')}
              </Typography>
            </Box>

            <Button
              variant="outlined"
              fullWidth
              onClick={() => void submit()}
              disabled={submitting}
              data-testid="forgot-retry"
            >
              {submitting ? t('passwordReset.request.submitting') : t('passwordReset.unavailable.retry')}
            </Button>
            <Button fullWidth sx={{ mt: 1 }} onClick={backToSignIn}>
              {t('passwordReset.backToSignIn')}
            </Button>
          </Box>
        )}

        {phase === 'throttled' && (
          <Box textAlign="center" data-testid="forgot-throttled">
            <Typography variant="h5" fontWeight={700} gutterBottom>
              {t('passwordReset.throttled.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              {t('passwordReset.throttled.body', { seconds: retryAfterSeconds })}
            </Typography>
            <Alert severity="info" sx={{ mb: 2, textAlign: 'left' }}>
              {t('passwordReset.throttled.noEmail')}
            </Alert>
            {emailError && (
              <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
                {emailError}
              </Alert>
            )}
            <Button
              variant="contained"
              fullWidth
              disabled={retryAfterSeconds > 0 || submitting}
              onClick={() => void submit()}
              data-testid="forgot-throttled-resend"
            >
              {retryAfterSeconds > 0
                ? t('passwordReset.throttled.button', { seconds: retryAfterSeconds })
                : t('passwordReset.confirmation.resend')}
            </Button>
            <Button fullWidth sx={{ mt: 1 }} onClick={backToSignIn}>
              {t('passwordReset.backToSignIn')}
            </Button>
            <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 2 }}>
              {t('passwordReset.throttled.hint')}
            </Typography>
          </Box>
        )}

        {phase === 'federated' && (
          <Box data-testid="forgot-federated">
            <FederatedPasswordNotice
              mode="request"
              providerName={providerName}
              onGoToProvider={userProvider ? goToProvider : undefined}
              onBackToSignIn={backToSignIn}
            />
          </Box>
        )}
      </Paper>
    </Container>
  )
}

export default ForgotPasswordPage
