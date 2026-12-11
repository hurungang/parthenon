/**
 * CheckEmailPage — the post-registration screen (`/check-email`, public).
 *
 * Registration never signs anyone in: the account, workspace and root
 * membership exist, but the account is `unverified` and sign-in stays locked
 * until the emailed link is opened. This screen therefore **replaces
 * onboarding** — it shows:
 *
 *  - the registered address,
 *  - the honest send outcome from the registration response
 *    (`sent` / `unconfirmed` / `unavailable`),
 *  - what was created and what is still locked,
 *  - a throttled resend action (shared hook — never claims more than the API),
 *  - the 24-hour single-use expiry note and the route back to sign-in.
 *
 * The registration result arrives through router state (no URL query, no
 * storage): a failed send never turns into a success, and nothing here writes
 * a token or touches the auth store.
 */
import { useState } from 'react'
import { Link as RouterLink, useLocation } from 'react-router-dom'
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
import MailOutlineIcon from '@mui/icons-material/MailOutline'
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline'
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline'
import { useTranslation } from 'react-i18next'
import type { VerificationOutcome } from '../../api/verificationApi'
import { useVerificationResend } from '../../hooks/useVerificationResend'

/** Router state handed over by `SignUpPage` (never persisted). */
export interface CheckEmailLocationState {
  email?: string
  workspaceName?: string
  workspaceSlug?: string
  /** `null`/absent when the screen was opened directly (no known outcome). */
  outcome?: VerificationOutcome | null
  detail?: string | null
}

const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export function CheckEmailPage() {
  const { t } = useTranslation()
  const location = useLocation()
  const state = (location.state ?? null) as CheckEmailLocationState | null

  const [email, setEmail] = useState(state?.email ?? '')
  const [outcome] = useState<VerificationOutcome | null>(state?.outcome ?? null)

  const resend = useVerificationResend({ email, initialOutcome: outcome })
  const emailValid = EMAIL_PATTERN.test(email.trim())
  const workspaceName = state?.workspaceName ?? state?.workspaceSlug ?? null

  const outcomeSeverity =
    outcome === 'sent' ? 'success' : outcome === 'unconfirmed' ? 'warning' : 'error'

  return (
    <Container maxWidth="sm" sx={{ mt: 6, mb: 8 }} data-testid="check-email-page">
      <Paper elevation={3} sx={{ p: 5 }}>
        <Box textAlign="center" mb={2}>
          <MailOutlineIcon color="primary" sx={{ fontSize: 44, mb: 1 }} />
          <Typography variant="h4" fontWeight={700} gutterBottom>
            {t('verification.checkEmail.title')}
          </Typography>
          <Typography variant="body1" color="text.secondary">
            {email
              ? t('verification.checkEmail.subtitle', { email })
              : t('verification.checkEmail.subtitleNoEmail')}
          </Typography>
        </Box>

        {email && (
          <Box textAlign="center" sx={{ my: 2 }}>
            <Typography
              component="span"
              data-testid="check-email-address"
              sx={{ fontFamily: 'monospace', fontSize: 15 }}
            >
              {email}
            </Typography>
          </Box>
        )}

        {!state && (
          <Alert severity="info" sx={{ mb: 2 }}>
            {t('verification.checkEmail.directOpen')}
          </Alert>
        )}

        <List dense disablePadding sx={{ mb: 2 }}>
          <ListItem disableGutters>
            <ListItemIcon sx={{ minWidth: 32 }}>
              <ErrorOutlineIcon color="warning" fontSize="small" />
            </ListItemIcon>
            <ListItemText
              primary={t('verification.checkEmail.accountCreated')}
              secondary={t('verification.checkEmail.accountCreatedDetail')}
            />
          </ListItem>
          <ListItem disableGutters>
            <ListItemIcon sx={{ minWidth: 32 }}>
              <CheckCircleOutlineIcon color="success" fontSize="small" />
            </ListItemIcon>
            <ListItemText
              primary={t('verification.checkEmail.workspaceCreated')}
              secondary={
                workspaceName
                  ? t('verification.checkEmail.workspaceCreatedDetail', {
                      name: workspaceName,
                    })
                  : t('verification.checkEmail.workspaceCreatedDetailNoName')
              }
            />
          </ListItem>
          <ListItem disableGutters>
            <ListItemIcon sx={{ minWidth: 32 }}>
              <ErrorOutlineIcon color="error" fontSize="small" />
            </ListItemIcon>
            <ListItemText
              primary={t('verification.checkEmail.signInLocked')}
              secondary={t('verification.checkEmail.signInLockedDetail')}
            />
          </ListItem>
        </List>

        {/* Honest send outcome (registration result) — never a bare success. */}
        {outcome ? (
          <Alert
            severity={outcomeSeverity}
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="check-email-outcome"
            data-outcome={outcome}
          >
            <strong>{t(`verification.checkEmail.outcome.${outcome}.title`)}</strong>
            <div>{t(`verification.checkEmail.outcome.${outcome}.body`, { email })}</div>
          </Alert>
        ) : (
          <Alert
            severity="info"
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="check-email-outcome"
            data-outcome="unknown"
          >
            {t('verification.checkEmail.outcome.unknown')}
          </Alert>
        )}

        {/* Resend outcome from a resend request (honest, never upgraded). */}
        {resend.outcome && resend.status !== null && (
          <Alert
            severity={resend.outcome === 'unconfirmed' ? 'warning' : 'error'}
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="verification-resend-outcome"
            data-outcome={resend.outcome}
          >
            <strong>{t(`verification.resend.outcome.${resend.outcome}.title`)}</strong>
            <div>{t(`verification.resend.outcome.${resend.outcome}.body`, { email })}</div>
          </Alert>
        )}

        {resend.throttled && (
          <Alert
            severity="warning"
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="verification-resend-throttled"
          >
            <strong>{t('verification.resend.throttled.title')}</strong>
            <div>
              {t('verification.resend.throttled.body', {
                seconds: resend.retryAfterSeconds,
              })}
            </div>
          </Alert>
        )}

        {resend.error !== null && (
          <Alert
            severity="error"
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="verification-resend-error"
          >
            {t('verification.resend.failed')}
          </Alert>
        )}

        {/* Resend form: the address is already known unless opened directly. */}
        {!state?.email && (
          <TextField
            label={t('verification.checkEmail.emailInputLabel')}
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            fullWidth
            margin="normal"
            autoComplete="email"
            helperText={t('verification.checkEmail.emailInputHelper')}
            data-testid="check-email-email-input"
          />
        )}

        <Button
          variant="outlined"
          fullWidth
          onClick={() => void resend.resend()}
          disabled={!resend.canResend || !emailValid}
          startIcon={resend.sending ? <CircularProgress size={16} /> : undefined}
          data-testid="verification-resend-button"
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
          data-testid="verification-resend-hint"
        >
          {resend.retryAfterSeconds > 0
            ? t('verification.resend.retryIn', { seconds: resend.retryAfterSeconds })
            : t('verification.resend.hint')}
        </Typography>

        <Typography
          variant="caption"
          color="text.secondary"
          component="p"
          textAlign="center"
          sx={{ mt: 2 }}
        >
          {t('verification.checkEmail.expiryNote')}
        </Typography>

        <Box textAlign="center" mt={3}>
          <Button component={RouterLink} to="/login" size="small">
            {t('verification.checkEmail.backToSignIn')}
          </Button>
        </Box>
      </Paper>
    </Container>
  )
}

export default CheckEmailPage
