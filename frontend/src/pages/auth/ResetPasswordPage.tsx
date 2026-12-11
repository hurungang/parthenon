/**
 * ResetPasswordPage — public single-use token redemption (`/reset-password?token=`).
 *
 * The raw token is read from the URL **once** into component state and is never
 * written to local/session storage; it is cleared on success. The page renders
 * the server's real outcomes:
 *
 *  - valid            → new password + confirmation + the shared rules checklist
 *  - expired / used / superseded / revoked / invalid → a reason-specific panel
 *    with "request a new link" (a missing token renders the unusable panel, not
 *    an error page)
 *  - weak password     → inline rule error; the token stays usable
 *  - federated account → the provider-owned notice
 *  - success           → **no session is minted**: every session, including this
 *    one, was signed out by the credential-generation bump. Stored tokens are
 *    cleared and the user is directed to sign in again. An unverified account
 *    stays blocked from sign-in until verification; the resend action is offered
 *    right there.
 */
import { useEffect, useState, type ReactNode } from 'react'
import { Link as RouterLink, useNavigate, useSearchParams } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Container,
  List,
  ListItem,
  ListItemIcon,
  ListItemText,
  Paper,
  TextField,
  Typography,
} from '@mui/material'
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline'
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline'
import LockResetIcon from '@mui/icons-material/LockReset'
import { useTranslation } from 'react-i18next'
import {
  extractPasswordApiError,
  redeemPasswordReset,
  resetLinkStateFromErrorCode,
  type PasswordResetRedeemResult,
  type ResetLinkState,
} from '../../api/passwordResetApi'
import { PasswordRulesChecklist } from '../../components/auth/PasswordRulesChecklist'
import { isPasswordValid } from '../../utils/passwordRules'
import { FederatedPasswordNotice } from '../../components/auth/FederatedPasswordNotice'
import { PasswordMailDeliveryNotice } from '../../components/auth/PasswordMailDeliveryNotice'
import { useVerificationResend } from '../../hooks/useVerificationResend'
import { useAuthStore } from '../../stores/authStore'

type ResetPhase =
  | { kind: 'form' }
  | { kind: 'success'; result: PasswordResetRedeemResult }
  | { kind: 'refused'; state: ResetLinkState }
  | { kind: 'federated' }

export function ResetPasswordPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const { clearSession } = useAuthStore()

  // Read once: the raw token never leaves component state and is never stored.
  const [token, setToken] = useState(() => (searchParams.get('token') ?? '').trim())
  const [phase, setPhase] = useState<ResetPhase>(
    token === '' ? { kind: 'refused', state: 'invalid' } : { kind: 'form' },
  )

  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [showMatchError, setShowMatchError] = useState(false)

  // Verification resend for the success state of an unverified account. The
  // reset response carries no address, so the user supplies their own.
  const [verifyEmail, setVerifyEmail] = useState('')
  const resend = useVerificationResend({ email: verifyEmail })

  const rulesValid = isPasswordValid(newPassword)
  const passwordsMatch = newPassword === confirmPassword
  const canSubmit =
    !submitting &&
    token !== '' &&
    rulesValid &&
    newPassword !== '' &&
    confirmPassword !== ''

  // The form's only busy state ends with the request; nothing else to tick.
  useEffect(() => {
    if (phase.kind === 'success') {
      setNewPassword('')
      setConfirmPassword('')
    }
  }, [phase.kind])

  const submit = async () => {
    if (!canSubmit) return
    if (!passwordsMatch) {
      setShowMatchError(true)
      return
    }
    setFormError(null)
    setShowMatchError(false)
    setSubmitting(true)
    try {
      const result = await redeemPasswordReset(token, newPassword)
      // The generation bump already ended every session; clear local tokens so
      // this browser holds no stale credential, then drop the raw token.
      clearSession()
      setToken('')
      setPhase({ kind: 'success', result })
    } catch (err) {
      const detail = extractPasswordApiError(err)
      const linkState = detail ? resetLinkStateFromErrorCode(detail.code) : null
      if (linkState) {
        setPhase({ kind: 'refused', state: linkState })
      } else if (detail?.code === 'weak_password') {
        setFormError(t('passwordReset.reset.weakPassword'))
      } else if (detail?.code === 'federated_account') {
        setPhase({ kind: 'federated' })
      } else {
        setFormError(t('passwordReset.errors.generic'))
      }
    } finally {
      setSubmitting(false)
    }
  }

  if (phase.kind === 'refused') {
    return (
      <ResetShell testId={`reset-password-${phase.state}`}>
        <Box textAlign="center">
          <ErrorOutlineIcon color="warning" sx={{ fontSize: 52, mb: 2 }} />
          <Typography variant="h5" fontWeight={700} gutterBottom>
            {t(`passwordReset.reset.state.${phase.state}.title`)}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
            {t(`passwordReset.reset.state.${phase.state}.body`)}
          </Typography>
        </Box>
        <Button
          component={RouterLink}
          to="/forgot-password"
          variant="contained"
          fullWidth
          data-testid="reset-request-new-link"
        >
          {t('passwordReset.reset.requestNewLink')}
        </Button>
        <Button component={RouterLink} to="/login" fullWidth sx={{ mt: 1 }}>
          {t('passwordReset.reset.signInInstead')}
        </Button>
      </ResetShell>
    )
  }

  if (phase.kind === 'federated') {
    return (
      <ResetShell testId="reset-password-federated">
        <FederatedPasswordNotice
          mode="reset"
          onBackToSignIn={() => navigate('/login')}
        />
      </ResetShell>
    )
  }

  if (phase.kind === 'success') {
    const result = phase.result
    const verificationRequired = result.email_verification_required
    return (
      <ResetShell testId="reset-password-success">
        <Box textAlign="center">
          <CheckCircleOutlineIcon color="success" sx={{ fontSize: 52, mb: 1 }} />
          <Typography variant="h5" fontWeight={700} gutterBottom>
            {t('passwordReset.success.title')}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            {t('passwordReset.success.subtitle')}
          </Typography>
        </Box>

        <List dense disablePadding sx={{ mb: 2 }}>
          <ListItem disableGutters alignItems="flex-start">
            <ListItemIcon sx={{ minWidth: 32 }}>
              <CheckCircleOutlineIcon color="success" fontSize="small" />
            </ListItemIcon>
            <ListItemText
              primary={t('passwordReset.success.signedOutTitle')}
              secondary={t('passwordReset.success.signedOutBody')}
            />
          </ListItem>
        </List>

        <PasswordMailDeliveryNotice delivery={result.delivery} />

        {verificationRequired && (
          <Box data-testid="reset-verification-required" sx={{ mb: 2 }}>
            <Alert severity="warning" sx={{ mb: 1.5, textAlign: 'left' }}>
              <strong>{t('passwordReset.success.verifyRequiredTitle')}</strong>
              <div>{t('passwordReset.success.verifyRequiredBody')}</div>
            </Alert>

            <TextField
              label={t('passwordReset.success.verifyEmailLabel')}
              type="email"
              value={verifyEmail}
              onChange={(e) => setVerifyEmail(e.target.value)}
              fullWidth
              margin="normal"
              autoComplete="email"
              helperText={t('passwordReset.success.verifyEmailHelper')}
              data-testid="reset-verify-email-input"
            />

            {resend.outcome && resend.status !== null && (
              <Alert
                severity={resend.outcome === 'unconfirmed' ? 'warning' : 'error'}
                sx={{ mb: 1.5, textAlign: 'left' }}
                data-testid="reset-resend-outcome"
              >
                <strong>{t(`verification.resend.outcome.${resend.outcome}.title`)}</strong>
                <div>
                  {t(`verification.resend.outcome.${resend.outcome}.body`, {
                    email: verifyEmail,
                  })}
                </div>
              </Alert>
            )}

            {resend.throttled && (
              <Alert severity="warning" sx={{ mb: 1.5, textAlign: 'left' }}>
                <strong>{t('verification.resend.throttled.title')}</strong>
                <div>
                  {t('verification.resend.throttled.body', {
                    seconds: resend.retryAfterSeconds,
                  })}
                </div>
              </Alert>
            )}

            {resend.error !== null && (
              <Alert severity="error" sx={{ mb: 1.5, textAlign: 'left' }}>
                {t('verification.resend.failed')}
              </Alert>
            )}

            <Button
              variant="outlined"
              fullWidth
              onClick={() => void resend.resend()}
              disabled={!resend.canResend}
              startIcon={resend.sending ? <CircularProgress size={16} /> : undefined}
              data-testid="reset-resend-verification"
            >
              {resend.sending
                ? t('verification.resend.sending')
                : t('verification.resend.action')}
            </Button>
            <Typography
              variant="caption"
              color="text.secondary"
              component="p"
              textAlign="center"
              sx={{ mt: 1 }}
            >
              {resend.retryAfterSeconds > 0
                ? t('verification.resend.retryIn', { seconds: resend.retryAfterSeconds })
                : t('verification.resend.hint')}
            </Typography>
          </Box>
        )}

        <Button
          variant="contained"
          fullWidth
          onClick={() => navigate('/login', { replace: true })}
          data-testid="reset-continue-to-sign-in"
        >
          {t('passwordReset.success.continueToSignIn')}
        </Button>
      </ResetShell>
    )
  }

  return (
    <ResetShell testId="reset-password-form">
      <Box textAlign="center" mb={2}>
        <LockResetIcon color="primary" sx={{ fontSize: 46, mb: 1 }} />
        <Typography variant="h5" fontWeight={700} gutterBottom>
          {t('passwordReset.reset.title')}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {t('passwordReset.reset.subtitle')}
        </Typography>
      </Box>

      {formError && (
        <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
          {formError}
        </Alert>
      )}

      <TextField
        label={t('passwordReset.reset.newPassword')}
        type="password"
        value={newPassword}
        onChange={(e) => setNewPassword(e.target.value)}
        fullWidth
        margin="normal"
        autoComplete="new-password"
        autoFocus
        error={formError !== null}
        data-testid="reset-new-password"
      />
      <PasswordRulesChecklist password={newPassword} />

      <TextField
        label={t('passwordReset.reset.confirmPassword')}
        type="password"
        value={confirmPassword}
        onChange={(e) => {
          setConfirmPassword(e.target.value)
          setShowMatchError(false)
        }}
        onBlur={() => setShowMatchError(confirmPassword !== '' && !passwordsMatch)}
        fullWidth
        margin="normal"
        autoComplete="new-password"
        error={showMatchError}
        helperText={showMatchError ? t('passwordReset.reset.matchError') : undefined}
        data-testid="reset-confirm-password"
      />

      <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>
        {t('passwordReset.reset.expiryHint')}
      </Typography>

      <Button
        variant="contained"
        fullWidth
        sx={{ mt: 2 }}
        disabled={!canSubmit}
        onClick={() => void submit()}
        data-testid="reset-submit"
      >
        {submitting ? t('passwordReset.reset.submitting') : t('passwordReset.reset.submit')}
      </Button>
      <Button component={RouterLink} to="/login" fullWidth sx={{ mt: 1 }}>
        {t('passwordReset.reset.cancel')}
      </Button>
    </ResetShell>
  )
}

/** Centred card shared by every reset state. */
function ResetShell({ testId, children }: { testId: string; children: ReactNode }) {
  return (
    <Container maxWidth="sm" sx={{ mt: 8, mb: 8 }}>
      <Paper elevation={3} sx={{ p: 5 }} data-testid={testId}>
        {children}
      </Paper>
    </Container>
  )
}

export default ResetPasswordPage
