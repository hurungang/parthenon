/**
 * ChangePasswordPage — signed-in password change (`/settings/security`).
 *
 * Only reachable by an authenticated route, and linked from the account menu
 * only for platform-issued sessions (the `platform_account` claim). The server
 * stays authoritative: a federated session that reaches this page is refused
 * with the provider-owned notice.
 *
 * The form shows the account-wide notice (the credential is one account across
 * every workspace), the current password, the new password with the shared
 * rules checklist and a confirmation match check. A wrong current password is
 * rendered inline and never signs the user out (the backend returns `400`, not
 * `401`, precisely so the shared interceptor's expiry path is not triggered).
 *
 * On success the returned re-minted token replaces the stored one, so this
 * device stays signed in while every other device's older token stops
 * validating. The password-changed mail outcome is reported honestly — an
 * unavailable or failed notice is never presented as a delivered email.
 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  Container,
  Divider,
  List,
  ListItem,
  ListItemIcon,
  ListItemText,
  Paper,
  TextField,
  Typography,
} from '@mui/material'
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline'
import { useTranslation } from 'react-i18next'
import {
  changePassword,
  extractPasswordApiError,
  type ChangePasswordResult,
} from '../../api/passwordResetApi'
import { PasswordRulesChecklist } from '../../components/auth/PasswordRulesChecklist'
import { isPasswordValid } from '../../utils/passwordRules'
import { FederatedPasswordNotice } from '../../components/auth/FederatedPasswordNotice'
import { PasswordMailDeliveryNotice } from '../../components/auth/PasswordMailDeliveryNotice'
import { useAuthStore } from '../../stores/authStore'

type ChangePhase = 'form' | 'success' | 'federated'

export function ChangePasswordPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { claims, setToken } = useAuthStore()

  const platformIssued = claims?.platform_account === true
  const accountEmail = claims?.email ?? claims?.preferred_username ?? ''

  const [phase, setPhase] = useState<ChangePhase>(platformIssued ? 'form' : 'federated')
  const [result, setResult] = useState<ChangePasswordResult | null>(null)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [currentPasswordError, setCurrentPasswordError] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [showMatchError, setShowMatchError] = useState(false)

  const rulesValid = isPasswordValid(newPassword)
  const passwordsMatch = newPassword === confirmPassword
  const canSubmit =
    !submitting &&
    currentPassword !== '' &&
    newPassword !== '' &&
    confirmPassword !== '' &&
    rulesValid

  const submit = async () => {
    if (!canSubmit) return
    setCurrentPasswordError(null)
    setFormError(null)
    if (!passwordsMatch) {
      setShowMatchError(true)
      return
    }
    setShowMatchError(false)
    setSubmitting(true)
    try {
      const changed = await changePassword({
        current_password: currentPassword,
        new_password: newPassword,
      })
      // Replace the stored token so THIS device keeps a valid session at the
      // new credential generation (the in-memory claims and the
      // `parthenon:access_token_refreshed` broadcast update with it).
      setToken(changed.access_token)
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setResult(changed)
      setPhase('success')
    } catch (err) {
      const detail = extractPasswordApiError(err)
      if (detail?.code === 'invalid_current_password') {
        // 400, not 401: the user stays on the page and keeps their session.
        setCurrentPasswordError(t('changePassword.currentPasswordIncorrect'))
      } else if (detail?.code === 'weak_password') {
        setFormError(t('changePassword.weakPassword'))
      } else if (detail?.code === 'federated_account') {
        setPhase('federated')
      } else {
        setFormError(t('passwordReset.errors.generic'))
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Container maxWidth="md" sx={{ py: 4 }} data-testid="change-password-page">
      <Typography variant="h4" fontWeight={700} gutterBottom>
        {t('changePassword.title')}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        {accountEmail
          ? t('changePassword.subtitle', { email: accountEmail })
          : t('changePassword.subtitleNoEmail')}
      </Typography>

      {phase === 'federated' && (
        <Paper elevation={1} sx={{ p: 4 }}>
          <FederatedPasswordNotice
            mode="change"
            onBackToSignIn={() => navigate('/login')}
          />
        </Paper>
      )}

      {phase === 'form' && (
        <Paper elevation={1} sx={{ p: 4 }} data-testid="change-password-form">
          <Alert severity="info" sx={{ mb: 3, textAlign: 'left' }}>
            <strong>{t('changePassword.accountWideTitle')}</strong>
            <div>{t('changePassword.accountWideBody')}</div>
          </Alert>

          {formError && (
            <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
              {formError}
            </Alert>
          )}

          <TextField
            label={t('changePassword.currentPassword')}
            type="password"
            value={currentPassword}
            onChange={(e) => {
              setCurrentPassword(e.target.value)
              setCurrentPasswordError(null)
            }}
            fullWidth
            margin="normal"
            autoComplete="current-password"
            error={currentPasswordError !== null}
            helperText={currentPasswordError ?? undefined}
            data-testid="change-current-password"
          />

          <TextField
            label={t('changePassword.newPassword')}
            type="password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            fullWidth
            margin="normal"
            autoComplete="new-password"
            data-testid="change-new-password"
          />
          <PasswordRulesChecklist password={newPassword} />

          <TextField
            label={t('changePassword.confirmPassword')}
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
            helperText={showMatchError ? t('changePassword.matchError') : undefined}
            data-testid="change-confirm-password"
          />

          <Button
            variant="contained"
            fullWidth
            sx={{ mt: 2 }}
            disabled={!canSubmit}
            onClick={() => void submit()}
            data-testid="change-password-submit"
          >
            {submitting ? t('changePassword.submitting') : t('changePassword.submit')}
          </Button>
          <Button fullWidth sx={{ mt: 1 }} onClick={() => navigate('/account')}>
            {t('changePassword.cancel')}
          </Button>

          <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 2 }}>
            {t('changePassword.federatedHint')}
          </Typography>
        </Paper>
      )}

      {phase === 'success' && result && (
        <Paper elevation={1} sx={{ p: 4 }} data-testid="change-password-success">
          <Box textAlign="center" mb={2}>
            <CheckCircleOutlineIcon color="success" sx={{ fontSize: 48, mb: 1 }} />
            <Typography variant="h5" fontWeight={700} gutterBottom>
              {t('changePassword.success.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {t('changePassword.success.subtitle')}
            </Typography>
          </Box>

          <List dense disablePadding sx={{ mb: 2 }}>
            <ListItem disableGutters alignItems="flex-start">
              <ListItemIcon sx={{ minWidth: 32 }}>
                <CheckCircleOutlineIcon color="success" fontSize="small" />
              </ListItemIcon>
              <ListItemText
                primary={t('changePassword.success.otherSessionsTitle')}
                secondary={t('changePassword.success.otherSessionsBody')}
              />
            </ListItem>
            <ListItem disableGutters alignItems="flex-start">
              <ListItemIcon sx={{ minWidth: 32 }}>
                <CheckCircleOutlineIcon color="success" fontSize="small" />
              </ListItemIcon>
              <ListItemText
                primary={t('changePassword.success.accountWideTitle')}
                secondary={t('changePassword.success.accountWideBody')}
              />
            </ListItem>
          </List>

          <Divider sx={{ mb: 2 }} />

          {/* Honest delivery outcome — never a false "email sent". */}
          <PasswordMailDeliveryNotice
            delivery={result.delivery}
            testId="change-mail-delivery"
          />

          <Button
            variant="contained"
            fullWidth
            onClick={() => navigate('/account')}
            data-testid="change-password-done"
          >
            {t('changePassword.success.done')}
          </Button>
        </Paper>
      )}
    </Container>
  )
}

export default ChangePasswordPage
