/**
 * SignUpPage — PUBLIC account-first self-serve registration.
 *
 * Two steps: account (email + password) → organization (name + unique
 * address).  Client- and server-side validation; duplicate-email,
 * one-tenant-per-user and address-conflict errors surface clearly.
 *
 * Registration is an **admission gate**: when the deployment's platform email
 * integration cannot send verification mail the form is replaced by the
 * deployment-level unavailable notice (the public availability probe, plus the
 * service's own 503 refusal).  On success the account, workspace and root
 * membership exist but **no session is issued** — the page routes to the
 * check-email screen with the honest send outcome and never touches the auth
 * store or onboarding.
 */
import { useMemo, useState } from 'react'
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Container,
  Paper,
  Step,
  StepLabel,
  Stepper,
  TextField,
  Typography,
} from '@mui/material'
import PersonAddIcon from '@mui/icons-material/PersonAdd'
import { useTranslation } from 'react-i18next'
import { Link as RouterLink, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { useAuthStore } from '../../stores/authStore'
import { registerAccount, type RegisterAccountResult } from '../../api/tenantAuthApi'
import {
  getRegistrationAvailability,
  getRegistrationUnavailableDetail,
  type RegistrationUnavailableReason,
} from '../../api/verificationApi'
import { PlatformEmailAvailabilityNotice } from '../../components/email/PlatformEmailAvailabilityNotice'
import type { CheckEmailLocationState } from './CheckEmailPage'

const SLUG_PATTERN = /^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$/
const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

/** React Query key for the public registration-availability probe. */
export const REGISTRATION_AVAILABILITY_QUERY_KEY = ['auth', 'registration-availability'] as const

export function SignUpPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { multiTenancyEnabled } = useAuthStore()

  const [step, setStep] = useState<0 | 1>(0)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [organizationName, setOrganizationName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugTouched, setSlugTouched] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [signupError, setSignupError] = useState<string | null>(null)
  /** Reason captured from a 503 registration refusal (gate closed). */
  const [closedReason, setClosedReason] = useState<RegistrationUnavailableReason | null>(null)

  // Public, account-free readiness probe: the form is offered only while the
  // gate is open. A closed probe is the same deployment-level fact the service
  // enforces before any write.
  const { data: availability } = useQuery({
    queryKey: REGISTRATION_AVAILABILITY_QUERY_KEY,
    queryFn: getRegistrationAvailability,
    staleTime: 60_000,
    retry: false,
  })
  const probeClosedReason: RegistrationUnavailableReason | null =
    availability && !availability.registration_open
      ? (availability.reason ?? 'not_configured')
      : null
  const gateClosedReason = closedReason ?? probeClosedReason

  const switchResolved = multiTenancyEnabled !== null
  const tenancyOff = multiTenancyEnabled === false

  // Address auto-derived from the organization name until edited
  const handleOrganizationName = (value: string) => {
    setOrganizationName(value)
    if (!slugTouched) {
      setSlug(
        value
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, '-')
          .replace(/^-+|-+$/g, '')
          .slice(0, 63),
      )
    }
  }

  const step0Error = useMemo(() => {
    if (!EMAIL_PATTERN.test(email.trim())) return t('signup.error.email')
    if (password.length < 8 || !/[A-Za-z]/.test(password) || !/[0-9]/.test(password))
      return t('signup.error.password')
    if (password !== confirmPassword) return t('signup.error.passwordMismatch')
    return null
  }, [email, password, confirmPassword, t])

  const step1Error = useMemo(() => {
    if (!organizationName.trim()) return t('signup.error.orgName')
    if (!SLUG_PATTERN.test(slug.trim()))
      return t('signup.error.slug')
    return null
  }, [organizationName, slug, t])

  const handleContinue = () => {
    setSignupError(null)
    if (step0Error) {
      setSignupError(step0Error)
      return
    }
    setStep(1)
  }

  /** Hand the verification-required result to the check-email screen. */
  const goToCheckEmail = (result: RegisterAccountResult) => {
    const state: CheckEmailLocationState = {
      email: result.email,
      workspaceName: result.name,
      workspaceSlug: result.slug,
      outcome: result.verification.outcome,
      detail: result.verification.detail ?? null,
    }
    navigate('/check-email', { state, replace: true })
  }

  const handleSubmit = async () => {
    setSignupError(null)
    if (gateClosedReason) return
    const clientError = step0Error ?? step1Error
    if (clientError) {
      setSignupError(clientError)
      return
    }
    try {
      setSubmitting(true)
      const result = await registerAccount({
        email: email.trim().toLowerCase(),
        password,
        organization_name: organizationName.trim(),
        slug: slug.trim().toLowerCase(),
      })
      // Verification-required result: NO token is stored, no auth state is
      // written and onboarding is never reached. The screen shows the honest
      // send outcome and the resend path.
      goToCheckEmail(result)
    } catch (err: unknown) {
      // A closed gate is a deployment-level refusal, not a form error: show
      // the shared availability notice and never submit again.
      const unavailable = getRegistrationUnavailableDetail(err)
      if (unavailable) {
        setClosedReason(unavailable.reason)
        setSignupError(null)
        return
      }
      const detail = (
        err as { response?: { data?: { detail?: unknown } } }
      )?.response?.data?.detail
      const message =
        typeof detail === 'string'
          ? detail
          : typeof err === 'object' && err !== null && 'message' in err
            ? String((err as Error).message)
            : t('signup.error.generic')
      setSignupError(translateServerError(message, t))
    } finally {
      setSubmitting(false)
    }
  }

  if (!switchResolved) {
    return (
      <Container maxWidth="sm" sx={{ mt: 12, textAlign: 'center' }}>
        <CircularProgress />
      </Container>
    )
  }

  return (
    <Container maxWidth="sm" sx={{ mt: 6, mb: 8 }}>
      <Paper elevation={3} sx={{ p: 5 }}>
        <Box textAlign="center" mb={3}>
          <PersonAddIcon color="primary" sx={{ fontSize: 44, mb: 1 }} />
          <Typography variant="h4" fontWeight={700} gutterBottom>
            {t('signup.title')}
          </Typography>
          <Typography variant="body1" color="text.secondary">
            {t('signup.subtitle')}
          </Typography>
        </Box>

        {tenancyOff && (
          <Alert severity="info" sx={{ mb: 3 }}>
            {t('signup.unavailable')}
          </Alert>
        )}

        {/* Deployment-level closed gate: same notice for every visitor, and
            the form is not offered at all (no account could be activated). */}
        {!tenancyOff && gateClosedReason && (
          <Box data-testid="signup-gate-closed">
            <PlatformEmailAvailabilityNotice
              availability={gateClosedReason === 'failing' ? 'failing' : 'not_configured'}
              context="registration"
              sx={{ mb: 3, textAlign: 'left' }}
            />
            <Alert severity="error" sx={{ mb: 3, textAlign: 'left' }}>
              <strong>{t('verification.registrationUnavailable.title')}</strong>
              <div>{t('verification.registrationUnavailable.body')}</div>
            </Alert>
            <Button component={RouterLink} to="/login" variant="outlined" fullWidth>
              {t('verification.registrationUnavailable.goToSignIn')}
            </Button>
          </Box>
        )}

        {!tenancyOff && !gateClosedReason && (
          <>
            <Stepper activeStep={step} sx={{ mb: 3 }}>
              <Step>
                <StepLabel>{t('signup.stepAccount')}</StepLabel>
              </Step>
              <Step>
                <StepLabel>{t('signup.stepOrganization')}</StepLabel>
              </Step>
            </Stepper>

            {signupError && (
              <Alert severity="error" sx={{ mb: 2 }} data-testid="signup-error">
                {signupError}
              </Alert>
            )}

            {step === 0 ? (
              <Box data-testid="signup-step-account">
                <TextField
                  label={t('signup.email')}
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  fullWidth
                  margin="normal"
                  autoComplete="email"
                  data-testid="signup-email-input"
                />
                <TextField
                  label={t('signup.password')}
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  fullWidth
                  margin="normal"
                  autoComplete="new-password"
                  helperText={t('signup.passwordHint')}
                  data-testid="signup-password-input"
                />
                <TextField
                  label={t('signup.confirmPassword')}
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  fullWidth
                  margin="normal"
                  autoComplete="new-password"
                />
                <Button
                  variant="contained"
                  fullWidth
                  size="large"
                  disabled={!email || !password || !confirmPassword}
                  onClick={handleContinue}
                  sx={{ mt: 2 }}
                >
                  {t('signup.continue')}
                </Button>
              </Box>
            ) : (
              <Box data-testid="signup-step-organization">
                <TextField
                  label={t('signup.orgName')}
                  value={organizationName}
                  onChange={(e) => handleOrganizationName(e.target.value)}
                  fullWidth
                  margin="normal"
                  data-testid="signup-org-name-input"
                />
                <TextField
                  label={t('signup.orgAddress')}
                  value={slug}
                  onChange={(e) => {
                    setSlugTouched(true)
                    setSlug(e.target.value.toLowerCase())
                  }}
                  fullWidth
                  margin="normal"
                  helperText={t('signup.orgAddressHint')}
                  InputProps={{ startAdornment: <Typography sx={{ mr: 0.5 }}>/</Typography> }}
                  data-testid="signup-slug-input"
                />
                <Box display="flex" gap={1} mt={2}>
                  <Button fullWidth onClick={() => setStep(0)}>
                    {t('app.back')}
                  </Button>
                  <Button
                    variant="contained"
                    fullWidth
                    disabled={submitting || !organizationName.trim() || !slug.trim()}
                    onClick={() => void handleSubmit()}
                    data-testid="signup-submit"
                  >
                    {submitting ? <CircularProgress size={20} /> : t('signup.createWorkspace')}
                  </Button>
                </Box>
              </Box>
            )}
          </>
        )}

        <Box textAlign="center" mt={3}>
          <Typography variant="body2" color="text.secondary" component="span">
            {t('signup.haveAccount')}{' '}
          </Typography>
          <Button component={RouterLink} to="/login" size="small">
            {t('signup.signIn')}
          </Button>
        </Box>
      </Paper>
    </Container>
  )
}

/** Map known server rejection messages to i18n keys where possible. */
function translateServerError(
  message: string,
  t: (key: string) => string,
): string {
  const lowered = message.toLowerCase()
  if (lowered.includes('email already exists'))
    return t('signup.error.emailExists')
  if (lowered.includes('already taken')) return t('signup.error.slugTaken')
  if (lowered.includes('only one organization') || lowered.includes('one organization'))
    return t('signup.error.oneTenantPerUser')
  if (lowered.includes('not available'))
    return t('verification.registrationUnavailable.title')
  return message
}
