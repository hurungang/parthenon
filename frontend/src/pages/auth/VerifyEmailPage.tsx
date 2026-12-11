/**
 * VerifyEmailPage — the public verification result page (`/verify-email?token=`).
 *
 * Opened from the emailed link. It reads the token **once** from the URL,
 * posts it to the public confirmation endpoint, and renders the server's
 * result:
 *
 *  - `verified`         → success: sign-in is unlocked (nothing else was)
 *  - `already_verified` → success: the address is already confirmed
 *  - `expired` / `consumed` / `superseded` / `revoked` / `unknown` → a
 *    distinct refusal panel with the "request a new link" route forward
 *
 * The token is never written to storage, no session is minted or accepted, and
 * the page never signs anyone in — it only routes them to `/login`. A missing
 * token renders an unusable-link panel rather than an error page.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link as RouterLink, useSearchParams } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Container,
  Paper,
  Typography,
} from '@mui/material'
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline'
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline'
import MarkEmailReadIcon from '@mui/icons-material/MarkEmailRead'
import { useTranslation } from 'react-i18next'
import {
  confirmEmailVerification,
  isVerificationAdmitted,
  type VerificationConfirmResult,
} from '../../api/verificationApi'
import { discoverTenant } from '../../api/tenantAuthApi'

type ConfirmPhase =
  | { kind: 'loading' }
  | { kind: 'error'; error: unknown }
  | { kind: 'done'; result: VerificationConfirmResult }
  | { kind: 'missing' }

export function VerifyEmailPage() {
  const { t } = useTranslation()
  const [searchParams] = useSearchParams()
  // Read once: the token never leaves component state and is never stored.
  const [token] = useState(() => (searchParams.get('token') ?? '').trim())
  // The link carries the workspace address (`&workspace=<slug>`); older
  // token-only links simply omit it. The confirmation response may return a
  // workspace too — preferred when present.
  const [workspaceParam] = useState(() =>
    (searchParams.get('workspace') ?? '').trim().toLowerCase(),
  )
  const [workspaceSlug, setWorkspaceSlug] = useState(workspaceParam)
  const [workspaceName, setWorkspaceName] = useState<string | null>(null)
  const [phase, setPhase] = useState<ConfirmPhase>(
    token === '' ? { kind: 'missing' } : { kind: 'loading' },
  )
  // Ref guard: the confirmation is issued exactly once per page visit,
  // including React StrictMode's doubled effect invocation.
  const startedRef = useRef(false)

  // Resolve the workspace NAME through public discovery so the landing page
  // names the workspace (not only its address). Never fails the page.
  useEffect(() => {
    if (workspaceParam === '') return
    let cancelled = false
    void discoverTenant(workspaceParam)
      .then((discovery) => {
        if (cancelled) return
        const tenant = discovery?.tenant ?? null
        if (!tenant) return
        setWorkspaceName((previous) => previous ?? tenant.name)
        setWorkspaceSlug((previous) => previous || tenant.slug)
      })
      .catch(() => {
        // Lookup failure is non-fatal: the token still confirms.
      })
    return () => {
      cancelled = true
    }
  }, [workspaceParam])

  const runConfirm = useCallback(async () => {
    if (token === '') {
      setPhase({ kind: 'missing' })
      return
    }
    setPhase({ kind: 'loading' })
    try {
      const result = await confirmEmailVerification(token)
      // Prefer the workspace the backend confirmed (works for legacy
      // token-only links: the workspace is then derived from the account).
      if (result.workspace_slug) setWorkspaceSlug(result.workspace_slug)
      if (result.workspace_name) setWorkspaceName(result.workspace_name)
      setPhase({ kind: 'done', result })
    } catch (error) {
      setPhase({ kind: 'error', error })
    }
  }, [token])

  useEffect(() => {
    if (startedRef.current) return
    startedRef.current = true
    void runConfirm()
  }, [runConfirm])

  // Continue into the workspace's own sign-in route when the address is
  // known; fall back to the plain sign-in page for legacy links.
  const signInTarget = workspaceSlug !== '' ? `/${workspaceSlug}/login` : '/login'
  const workspaceLabel =
    workspaceSlug !== ''
      ? t('verification.result.workspaceLabel', {
          name: workspaceName ?? workspaceSlug,
        })
      : null

  /** Explicit user retry after a transport failure (new attempt, same token). */
  const retry = () => {
    startedRef.current = true
    void runConfirm()
  }

  if (phase.kind === 'missing') {
    return (
      <ResultShell
        testId="verify-email-missing"
        icon={<ErrorOutlineIcon color="warning" sx={{ fontSize: 56, mb: 2 }} />}
        title={t('verification.result.missingToken.title')}
        subtitle={t('verification.result.missingToken.body')}
        workspaceLabel={workspaceLabel}
      >
        <Button component={RouterLink} to="/check-email" variant="contained" fullWidth>
          {t('verification.result.requestNewLink')}
        </Button>
        <Button component={RouterLink} to={signInTarget} fullWidth sx={{ mt: 1 }}>
          {t('verification.result.backToSignIn')}
        </Button>
      </ResultShell>
    )
  }

  if (phase.kind === 'loading') {
    return (
      <Container maxWidth="sm" sx={{ mt: 12, textAlign: 'center' }}>
        <CircularProgress aria-label={t('app.loading')} />
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
          {t('verification.result.verifying')}
        </Typography>
      </Container>
    )
  }

  if (phase.kind === 'error') {
    return (
      <ResultShell
        testId="verify-email-error"
        icon={<ErrorOutlineIcon color="error" sx={{ fontSize: 56, mb: 2 }} />}
        title={t('verification.result.error.title')}
        subtitle={t('verification.result.error.body')}
        workspaceLabel={workspaceLabel}
      >
        <Button variant="contained" fullWidth onClick={retry} data-testid="verify-email-retry">
          {t('verification.result.retry')}
        </Button>
        <Button component={RouterLink} to={signInTarget} fullWidth sx={{ mt: 1 }}>
          {t('verification.result.backToSignIn')}
        </Button>
      </ResultShell>
    )
  }

  const { result } = phase
  const admitted = isVerificationAdmitted(result.status)

  return (
    <ResultShell
      testId={`verify-email-${result.status}`}
      icon={
        admitted ? (
          <CheckCircleOutlineIcon color="success" sx={{ fontSize: 56, mb: 2 }} />
        ) : result.status === 'expired' ? (
          <MarkEmailReadIcon color="warning" sx={{ fontSize: 56, mb: 2 }} />
        ) : (
          <ErrorOutlineIcon color="warning" sx={{ fontSize: 56, mb: 2 }} />
        )
      }
      title={t(`verification.result.${result.status}.title`)}
      subtitle={t(`verification.result.${result.status}.body`)}
      workspaceLabel={workspaceLabel}
    >
      {admitted && (
        <Alert severity="success" sx={{ mb: 2, textAlign: 'left' }}>
          <strong>{t('verification.result.linkSpentTitle')}</strong>
          <div>{t('verification.result.linkSpentBody')}</div>
        </Alert>
      )}

      {admitted ? (
        <Button
          component={RouterLink}
          to={signInTarget}
          variant="contained"
          fullWidth
          data-testid="verify-email-sign-in"
        >
          {workspaceSlug !== ''
            ? t('verification.result.continueToWorkspaceSignIn')
            : t('verification.result.continueToSignIn')}
        </Button>
      ) : (
        <>
          <Button
            component={RouterLink}
            to="/check-email"
            variant="contained"
            fullWidth
            data-testid="verify-email-request-new"
          >
            {t('verification.result.requestNewLink')}
          </Button>
          <Button component={RouterLink} to={signInTarget} fullWidth sx={{ mt: 1 }}>
            {t('verification.result.backToSignIn')}
          </Button>
        </>
      )}
    </ResultShell>
  )
}

/** Shared centred card used by every result panel. */
function ResultShell({
  testId,
  icon,
  title,
  subtitle,
  workspaceLabel,
  children,
}: {
  testId: string
  icon: ReactNode
  title: string
  subtitle: string
  /** Workspace name when the link (or confirmation) carried one. */
  workspaceLabel?: string | null
  children: ReactNode
}) {
  return (
    <Container maxWidth="sm" sx={{ mt: 8, mb: 8 }}>
      <Paper elevation={3} sx={{ p: 5, textAlign: 'center' }} data-testid={testId}>
        {icon}
        <Typography variant="h5" fontWeight={700} gutterBottom>
          {title}
        </Typography>
        {workspaceLabel && (
          <Typography
            variant="subtitle1"
            fontWeight={700}
            color="primary"
            data-testid="verify-workspace-name"
          >
            {workspaceLabel}
          </Typography>
        )}
        <Typography variant="body1" color="text.secondary" sx={{ mb: 3 }}>
          {subtitle}
        </Typography>
        <Box sx={{ textAlign: 'left' }}>{children}</Box>
      </Paper>
    </Container>
  )
}

export default VerifyEmailPage
