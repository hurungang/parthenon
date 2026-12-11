import { useState, useEffect, useRef } from 'react'
import {
  Button,
  Checkbox,
  Chip,
  Container,
  FormControlLabel,
  Link,
  List,
  ListItem,
  ListItemButton,
  ListItemText,
  TextField,
  Typography,
  Paper,
  Box,
  Divider,
  Alert,
  CircularProgress,
} from '@mui/material'
import LockOutlinedIcon from '@mui/icons-material/LockOutlined'
import { useTranslation } from 'react-i18next'
import {
  Link as RouterLink,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getIdentityProviders, getSuperAdminStatus, superAdminLogin } from '../../api/systemConfigApi'
import {
  discoverTenant,
  getEmailNotVerifiedOutcome,
  getRememberedTenantSlug,
  isWorkspaceSelectionRequired,
  loginPassword,
  selectWorkspace,
  setRememberedTenantSlug,
  setResolvedTenantSlug,
  type EmailNotVerifiedOutcome,
  type LoginPasswordResult,
  type WorkspaceOption,
  type WorkspaceSelectionRequired,
} from '../../api/tenantAuthApi'
import type { PublicTenantInfo } from '../../types'
import { useAuthStore } from '../../stores/authStore'
import { useVerificationResend } from '../../hooks/useVerificationResend'
import {
  getPasswordResetCapability,
  PASSWORD_RESET_CAPABILITY_QUERY_KEY,
} from '../../api/passwordResetApi'
import { PlatformEmailAvailabilityNotice } from '../../components/email/PlatformEmailAvailabilityNotice'

/**
 * Derive a workspace slug candidate from raw user input.
 *
 * Accepts a bare slug (`acme`, `test-com`) and tolerates a pasted host or
 * URL (`acme.example.com`, `https://acme.example.com/login`) by taking the
 * first DNS label — the tenant slug IS the first label of a workspace
 * address.  Workspace slugs are stored lowercase.
 */
export function extractSlugCandidate(input: string): string {
  let value = input.trim().toLowerCase()
  if (value === '') return ''
  // Tolerate a pasted full address: scheme, path, query and port.
  value = value.replace(/^https?:\/\//, '')
  value = value.split('/')[0] ?? value
  value = value.split('?')[0] ?? value
  value = value.split(':')[0] ?? value
  if (value.includes('.')) {
    value = value.split('.')[0] ?? value
  }
  return value
}

/**
 * Which stage of the workspace-address sign-in flow the page is in.
 * Only meaningful when the tenancy switch is ON and no tenant was derived
 * from the host — every other situation stays `idle` (legacy behaviour).
 */
type WorkspacePhase =
  | 'idle'      // tenancy off / unknown, or a host-derived tenant — legacy page
  | 'resolving' // tenancy on, no host tenant: checking route slug / ?workspace= / remembered
  | 'find'      // nothing bound yet — show the "find your workspace" card
  | 'card'      // workspace resolved via its address — tenant-branded sign-in card
  | 'recovery'  // `/.../<slug>/login` for an unknown or suspended workspace

/** Address-bound workspace that could not be signed in to. */
interface WorkspaceRecovery {
  slug: string
  tenant: PublicTenantInfo | null
  /** Discovery itself failed — distinguish from "no such workspace". */
  failed?: boolean
}

/** Static i18n keys per workspace role (avoids dynamic key construction). */
const ROLE_KEY: Record<WorkspaceOption['your_role'], string> = {
  platform_admin: 'auth.tenantPicker.role.platform_admin',
  tenant_admin: 'auth.tenantPicker.role.tenant_admin',
  member: 'auth.tenantPicker.role.member',
}

/**
 * Tenancy-aware sign-in page.
 *
 * - Multi-tenancy ON: primary email + password card (`loginPassword` — the
 *   self-registered platform account flow), the OIDC button when a
 *   user-scope provider is configured (never a gate), the "create your
 *   organization" link and a discreet platform-admin entry.
 * - No tenant in context (no host-derived tenant, nothing bound): a
 *   workspace-address step FIRST (AWS-style) — the visitor enters their
 *   workspace address/slug, the public discovery endpoint resolves it and
 *   the page re-renders as that tenant's branded, tenant-scoped sign-in
 *   card.  `?workspace=<slug>` deep-links straight to a card; a
 *   remembered workspace (`parthenon_login_tenant`) skips the finder.
 * - Multi-tenancy OFF (default): unchanged single-tenant behaviour —
 *   OIDC button plus the discreet platform-admin entry (no setup wizard:
 *   OIDC is configured in System Config after signing in).
 * - Tenant-scoped guards preserved: suspended/deleted tenants show no
 *   sign-in flows at all; a HOST-derived tenant without sign-in
 *   configured shows a contact-administrator notice.  A tenant reached by
 *   its address always shows the password form — a fresh tenant has no
 *   OIDC yet, and its owner signs in with the account they created at
 *   registration (`sign_in_ready` only reflects OIDC configuration).
 */
export function LoginPage() {
  const { t } = useTranslation()
  const {
    login,
    isAuthenticated,
    setToken,
    multiTenancyEnabled,
    resolvedTenant,
    refreshProviders,
    bindTenantSlug,
    clearResolvedTenant,
  } = useAuthStore()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  // Public `/<workspace>/login` route: the workspace address is the path.
  const params = useParams<{ slug?: string }>()
  const routeSlug = extractSlugCandidate(params.slug ?? '')

  // Platform admin (super admin) form state
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [loginError, setLoginError] = useState<string | null>(null)
  const [loggingIn, setLoggingIn] = useState(false)
  const [showSuperAdminForm, setShowSuperAdminForm] = useState(false)

  // Platform password sign-in (self-registered accounts) form state
  const [email, setEmail] = useState('')
  const [signInPassword, setSignInPassword] = useState('')
  const [signInError, setSignInError] = useState<string | null>(null)
  const [signingIn, setSigningIn] = useState(false)
  /**
   * Distinct sign-in admission refusal (`email_not_verified`): the password
   * was correct but the account's address is unconfirmed. Rendered in place of
   * the form; no token is stored and the auth store is untouched.
   */
  const [emailNotVerified, setEmailNotVerified] = useState<EmailNotVerifiedOutcome | null>(null)

  // Shared resend state for the refusal (in-flight dedupe + throttle hint).
  // Hooks run unconditionally; the address is empty until a refusal lands.
  const resend = useVerificationResend({
    email: emailNotVerified?.email ?? '',
    initialRetryAfterSeconds: emailNotVerified?.retry_after_seconds ?? null,
  })

  // Workspace-address sign-in state (multi-tenancy on only)
  const [phase, setPhase] = useState<WorkspacePhase>('idle')
  const [addressTenant, setAddressTenant] = useState<PublicTenantInfo | null>(null)
  const [workspaceInput, setWorkspaceInput] = useState('')
  const [rememberWorkspace, setRememberWorkspace] = useState(true)
  const [findError, setFindError] = useState<string | null>(null)
  const [lookingUp, setLookingUp] = useState(false)
  const [recovery, setRecovery] = useState<WorkspaceRecovery | null>(null)

  // Multi-workspace chooser state (post-credential).  The sign-in password is
  // cleared before this state is shown; only the short-lived selection
  // credential is kept in memory (never persisted).
  const [selection, setSelection] = useState<WorkspaceSelectionRequired | null>(null)
  const [selectingWorkspace, setSelectingWorkspace] = useState<string | null>(null)
  const [selectionError, setSelectionError] = useState<string | null>(null)
  // "Forgot the workspace?" — sign in without an address, then choose.
  const [forgotWorkspace, setForgotWorkspace] = useState(false)
  const forgotWorkspaceRef = useRef(false)

  // Multi-tenancy: the tenant in branding/guard context — either derived
  // from the host by AuthProvider or resolved here by its address.
  const addressFlowActive = multiTenancyEnabled === true && resolvedTenant === null
  // A `/<workspace>/login` path is an address flow even when the tenancy
  // switch is still in flight (or off) — it must never fall through to the
  // un-branded platform sign-in.
  const workspaceFlowActive = routeSlug !== '' || addressFlowActive
  // While the tenancy flag is in flight the phase stays `idle`; the moment
  // the address flow activates it is treated as resolving until the
  // auto-resolve effect lands on the finder, a workspace card or the
  // recovery state — so the legacy (platform) flows never flash in between.
  const effectivePhase: WorkspacePhase = workspaceFlowActive
    ? (phase === 'idle' ? 'resolving' : phase)
    : 'idle'
  const brandedTenant =
    resolvedTenant ?? (effectivePhase === 'card' ? addressTenant : null)

  // Tenant-scoped guards (suspended/deleted tenants show no sign-in flows)
  const tenantBlocked = multiTenancyEnabled && brandedTenant !== null && brandedTenant.status !== 'active'
  // Sign-in readiness gate for HOST-derived tenants only (unchanged legacy
  // behaviour) — see the component doc comment for the address-flow choice.
  const tenantSignInUnavailable =
    multiTenancyEnabled &&
    resolvedTenant !== null &&
    resolvedTenant.status === 'active' &&
    !resolvedTenant.sign_in_ready

  // Discover active providers and super admin status on load.  Keyed by
  // the bound workspace so the list re-resolves for the tenant context
  // right after the address flow binds a slug (apiClient attaches
  // X-Tenant from sessionStorage at request time).
  const contextSlug =
    resolvedTenant?.slug ?? (effectivePhase === 'card' ? addressTenant?.slug ?? null : null)
  // Phase 11 (task 11.6): the super-admin break-glass entry is available
  // ONLY at the root workspace — the entered/resolved workspace slug is
  // `root`, or no workspace is bound at all (the tenancy-off deployment
  // IS the root workspace; legacy host-flow rendering keeps the entry so
  // first-run bootstrap keeps working).
  const isRootWorkspace =
    !multiTenancyEnabled || contextSlug === null || contextSlug === 'root'
  const { data: providersData, isLoading: providersLoading } = useQuery({
    queryKey: ['system', 'identity-providers', contextSlug],
    queryFn: async () => {
      try {
        return await getIdentityProviders()
      } catch {
        return { items: [], total: 0 }
      }
    },
  })

  const { data: superAdminStatus, isLoading: superAdminLoading } = useQuery({
    queryKey: ['system', 'super-admin-status'],
    queryFn: async () => {
      try {
        return await getSuperAdminStatus()
      } catch {
        return null
      }
    },
  })

  // Deployment-level reset-mail availability. Public and account-free; used
  // only to render the honest note beside the forgot-password entry. A probe
  // failure leaves the entry point available (the request itself is
  // authoritative).
  const { data: resetCapability } = useQuery({
    queryKey: PASSWORD_RESET_CAPABILITY_QUERY_KEY,
    queryFn: async () => {
      try {
        return await getPasswordResetCapability()
      } catch {
        return null
      }
    },
    retry: false,
    staleTime: 60_000,
  })

  const isLoading = providersLoading || superAdminLoading

  useEffect(() => {
    if (isAuthenticated) navigate('/dashboard', { replace: true })
  }, [isAuthenticated, navigate])

  // ── Workspace-address flow: bind a resolved workspace to this tab ──────
  function bindWorkspace(tenant: PublicTenantInfo) {
    setAddressTenant(tenant)
    // Per-tab session binding — apiClient attaches X-Tenant on every
    // subsequent call (provider listing, password sign-in, ...).  Bind
    // through the store when available so provider discovery re-runs
    // reactively for the newly bound workspace.
    if (bindTenantSlug) {
      bindTenantSlug(tenant.slug)
    } else {
      setResolvedTenantSlug(tenant.slug)
    }
  }

  // Navigating to a different workspace address re-binds: clear the
  // "forgot the workspace?" override so the new address is honoured.
  useEffect(() => {
    forgotWorkspaceRef.current = false
    setForgotWorkspace(false)
  }, [routeSlug])

  // Auto-resolve on entry: the `/<workspace>/login` path wins, then
  // `?workspace=<slug>`, then the remembered workspace; anything else lands
  // on the find-workspace step.  The slug is ALWAYS re-verified through
  // public discovery before it is bound — a stale remembered slug (tenant
  // deleted, typo) degrades to the finder silently, while an address the
  // visitor typed/navigated to (the route) shows a recovery state.
  useEffect(() => {
    if (!workspaceFlowActive) return
    // "Forgot the workspace?" deliberately unbinds: never re-resolve.
    if (forgotWorkspaceRef.current) return
    let cancelled = false
    const resolveInitial = async () => {
      const paramSlug = extractSlugCandidate(searchParams.get('workspace') ?? '')
      const candidate = routeSlug || paramSlug || getRememberedTenantSlug() || ''
      if (candidate === '') {
        setRecovery(null)
        // No workspace address: sign in as a platform user directly.  The
        // post-credential chooser handles accounts with several memberships;
        // the workspace finder stays available as an explicit option.
        setPhase('card')
        return
      }
      // FIX-20260929-121120 / B1: the candidate is about to be re-verified
      // and is NOT yet confirmed — unbind it for the duration so it cannot
      // flow out on API calls (apiClient attaches X-Tenant from the
      // session binding on EVERY request). A verified discovery re-binds
      // below; an unknown one leaves the stale binding cleaned.
      setResolvedTenantSlug(null)
      // A stale binding matching the candidate must not survive any outcome
      // that does not re-bind it.
      const unbindIfMatches = () => {
        if (sessionStorage.getItem('parthenon_tenant_slug') === candidate) {
          setResolvedTenantSlug(null)
        }
      }
      try {
        const discovery = await discoverTenant(candidate)
        if (cancelled) return
        const tenant = discovery?.tenant ?? null
        if (tenant && tenant.status === 'active') {
          setRecovery(null)
          bindWorkspace(tenant)
          // Deep links and returning visitors decide remembering through
          // the finder's checkbox only — never implicitly.
          setPhase('card')
        } else if (tenant) {
          // Suspended/deleted workspace reached by its address.
          setRememberedTenantSlug(null)
          unbindIfMatches()
          setAddressTenant(null)
          setRecovery({ slug: candidate, tenant })
          setPhase('recovery')
        } else if (routeSlug !== '') {
          // Unknown workspace in the URL path: clear the recovery state with
          // a route to sign in elsewhere — never attempt a password sign-in
          // into a workspace that public discovery does not return.
          setRememberedTenantSlug(null)
          unbindIfMatches()
          setAddressTenant(null)
          setRecovery({ slug: candidate, tenant: null })
          setPhase('recovery')
        } else {
          // Unknown/deleted workspace from `?workspace=` or the remembered
          // hint (uniform null — no enumeration): degrade to the finder.
          setRememberedTenantSlug(null)
          unbindIfMatches()
          setPhase('find')
        }
      } catch {
        if (!cancelled) {
          if (routeSlug !== '') {
            setAddressTenant(null)
            setRecovery({ slug: candidate, tenant: null, failed: true })
            setPhase('recovery')
          } else {
            // Discovery unreachable — stay on the finder rather than guessing.
            setPhase('find')
          }
        }
      }
    }
    void resolveInitial()
    return () => { cancelled = true }
  }, [workspaceFlowActive, searchParams, routeSlug])

  // FIX-20260929-121120 / B3: staleness guard for finder lookups — a late
  // discovery resolution must never bind after a newer lookup started or
  // the component unmounted (mirrors the mount effect's `cancelled` flag).
  // The ref survives re-renders; the unmount cleanup flips `alive` so an
  // abandoned lookup's continuation cannot clobber a workspace bound later
  // (possibly by a fresh mount of this page).
  const lookupStateRef = useRef({ sequence: 0, alive: true })
  useEffect(() => {
    // Re-arm on (re)mount — StrictMode's double effect invocation must not
    // leave a live page permanently marked unmounted.
    lookupStateRef.current.alive = true
    return () => { lookupStateRef.current.alive = false }
  }, [])

  /** Finder submit: resolve the entered address and bind the workspace. */
  const handleFindWorkspace = async () => {
    const candidate = extractSlugCandidate(workspaceInput)
    if (candidate === '' || lookingUp) return
    setFindError(null)
    setLookingUp(true)
    const lookupState = lookupStateRef.current
    const sequence = ++lookupState.sequence
    const isCurrent = () => lookupState.alive && sequence === lookupState.sequence
    try {
      const discovery = await discoverTenant(candidate)
      // Stale lookup (unmounted, or a newer lookup superseded this one):
      // never bind, never touch state.
      if (!isCurrent()) return
      if (!discovery.tenant) {
        // Unknown slugs are indistinguishable from deleted tenants —
        // neutral error, no workspace enumeration.
        setFindError(t('auth.findWorkspace.notFound'))
        return
      }
      bindWorkspace(discovery.tenant)
      setRememberedTenantSlug(rememberWorkspace ? discovery.tenant.slug : null)
      setPhase('card')
      // Re-resolve the OIDC start config (issuer/client) for the newly
      // bound tenant context before the visitor uses the SSO button.
      void refreshProviders?.()
    } catch {
      if (isCurrent()) setFindError(t('auth.findWorkspace.lookupFailed'))
    } finally {
      // Only the still-current lookup owns the spinner state — a stale
      // continuation must not reset a newer lookup's flag.
      if (isCurrent()) setLookingUp(false)
    }
  }

  /** "Not your workspace?" — unbind this tab and return to the finder. */
  const handleSwitchWorkspace = () => {
    setRememberedTenantSlug(null)
    setResolvedTenantSlug(null)
    // FIX-20261001-235247: also drop the HOST-derived store tenant —
    // without this the phase stays `idle` (addressFlowActive false) and
    // the finder never renders after switching away from a host-bound
    // workspace.
    clearResolvedTenant?.()
    setAddressTenant(null)
    setWorkspaceInput('')
    setFindError(null)
    setRememberWorkspace(true)
    setRecovery(null)
    setForgotWorkspace(false)
    forgotWorkspaceRef.current = false
    setSelection(null)
    setSelectionError(null)
    setPhase('find')
    void refreshProviders?.()
  }

  /**
   * "Forgot the workspace?" — drop the address binding and sign in against
   * the account only.  A single membership still enters directly; several
   * memberships reach the chooser after the credentials are checked.
   */
  const handleForgotWorkspace = () => {
    forgotWorkspaceRef.current = true
    setForgotWorkspace(true)
    setRememberedTenantSlug(null)
    setResolvedTenantSlug(null)
    clearResolvedTenant?.()
    setRecovery(null)
    setSelection(null)
    setSelectionError(null)
    setSignInError(null)
    // Keep the branded card (and the visible workspace name) so the visitor
    // does not lose context; the binding itself stays cleared.
    setPhase('card')
  }

  /** Copy the public `/<slug>/login` share link with a confirmation. */
  // Provider / capability discovery
  const providers = providersData?.items ?? []
  const userProvider = providers.find((p) => p.provider_scope === 'user')
  const hasOidcProvider = !!userProvider?.is_enabled
  const providerName = userProvider?.display_name || t('auth.oidcProvider')
  const superAdminEnabled = superAdminStatus?.is_enabled ?? false

  // Multi-tenancy on → platform password sign-in is always available
  // (independent of OIDC/super-admin state).  `null` = discovery still in
  // flight — hold off, mirroring the sign-up entry link behaviour.
  const passwordSignInAvailable = multiTenancyEnabled === true
  const signInFlowsAvailable = !tenantBlocked && !tenantSignInUnavailable
  // Legacy flows render exactly as before on the idle phase (tenancy off,
  // host-derived tenant).  The address-resolved card reuses them under the
  // same guards; the resolving/find phases replace them entirely.
  const showSignInFlows =
    signInFlowsAvailable && (effectivePhase === 'idle' || effectivePhase === 'card')
  const noSignInAvailable =
    showSignInFlows && !passwordSignInAvailable && !hasOidcProvider && !superAdminEnabled

  // FIX-20261001-235247 (Defect 1): the "Use a different workspace" escape
  // hatch must be reachable in EVERY tenant-bound sign-in state — the
  // address-resolved card (root workspace included) AND the host-derived
  // legacy page (resolvedTenant set by AuthProvider — the phase stays
  // `idle` there, which previously hid the link entirely).  The finder
  // phase already IS the switch affordance; `resolving` is transient.
  // Tenancy OFF is excluded: that deployment IS the root workspace and no
  // other workspace exists (the finder itself requires tenancy on).
  const canSwitchWorkspace =
    multiTenancyEnabled === true &&
    (effectivePhase === 'card' || resolvedTenant !== null)

  /** Store a tenant-bound session exactly like the other auth flows. */
  const applySession = (result: LoginPasswordResult) => {
    localStorage.setItem('access_token', result.access_token)
    setToken(result.access_token)
    setResolvedTenantSlug(result.tenant_slug)
    navigate('/dashboard', { replace: true })
  }

  /**
   * Exchange the short-lived selection credential for the chosen workspace's
   * session.  No password is involved (or retained) at this point.
   */
  const completeWorkspaceSelection = async (
    selectionToken: string,
    workspace: string,
  ) => {
    setSelectingWorkspace(workspace)
    setSelectionError(null)
    try {
      const session = await selectWorkspace(selectionToken, workspace)
      applySession(session)
    } catch (err: unknown) {
      // Expired/invalid credential or a workspace removed between the two
      // steps: stay on the chooser with an actionable message and a route
      // back to the credential form.
      setSelectionError(
        extractLoginErrorMessage(err, t('auth.workspaceChooser.selectionFailed')),
      )
    } finally {
      setSelectingWorkspace(null)
    }
  }

  const handlePasswordSignIn = async () => {
    try {
      setSignInError(null)
      setEmailNotVerified(null)
      setSelection(null)
      setSelectionError(null)
      setSigningIn(true)
      // The addressed workspace (route / ?workspace= / remembered / host) is
      // passed explicitly unless the visitor chose "Forgot the workspace?".
      const workspaceForLogin = forgotWorkspace ? null : contextSlug
      const result = workspaceForLogin
        ? await loginPassword(
            email.trim().toLowerCase(),
            signInPassword,
            workspaceForLogin,
          )
        : await loginPassword(email.trim().toLowerCase(), signInPassword)

      if (isWorkspaceSelectionRequired(result)) {
        // Multi-membership: never retain the password while choosing.
        setSignInPassword('')
        const onlyWorkspace = result.workspaces.length === 1
          ? result.workspaces[0]
          : undefined
        if (onlyWorkspace) {
          // Defensive: a single visible workspace never needs a step.
          await completeWorkspaceSelection(
            result.selection_token,
            onlyWorkspace.tenant_slug,
          )
        } else {
          setSelection(result)
        }
        return
      }

      applySession(result)
    } catch (err: unknown) {
      // The distinct admission refusal is not a credential failure: render the
      // actionable "email not verified" panel with resend and store no token.
      const refusal = getEmailNotVerifiedOutcome(err)
      if (refusal) {
        setEmailNotVerified(refusal)
        setSignInError(null)
        if (refusal.email && refusal.email !== email) setEmail(refusal.email)
        return
      }
      // Wrong password / unknown account / workspace denial stay generic.
      setSignInError(extractLoginErrorMessage(err, t('auth.loginFailed')))
    } finally {
      setSigningIn(false)
    }
  }

  /** Leave the refusal panel and return to the credential form. */
  const handleBackToSignInForm = () => {
    setEmailNotVerified(null)
    setSignInError(null)
    setSignInPassword('')
    resend.reset()
  }

  const handleSuperAdminLogin = async () => {
    try {
      setLoginError(null)
      setLoggingIn(true)
      const result = await superAdminLogin(username, password)

      // Store the super admin token
      localStorage.setItem('access_token', result.access_token)
      localStorage.setItem('super_admin_token', result.access_token)
      setToken(result.access_token)

      navigate('/dashboard', { replace: true })
    } catch (err: unknown) {
      setLoginError(extractLoginErrorMessage(err, t('auth.loginFailed')))
    } finally {
      setLoggingIn(false)
    }
  }

  if (isLoading) {
    return (
      <Container maxWidth="sm" sx={{ mt: 12, textAlign: 'center' }}>
        <CircularProgress aria-label={t('app.loading')} />
      </Container>
    )
  }

  return (
    <Container maxWidth="sm" sx={{ mt: 12 }}>
      <Paper elevation={3} sx={{ p: 6, textAlign: 'center' }}>
        <LockOutlinedIcon color="primary" sx={{ fontSize: 56, mb: 2 }} />
        {/* Workspace branding: the NAME, prominently — never only the slug. */}
        {multiTenancyEnabled && brandedTenant !== null && brandedTenant.status === 'active' && (
          <Typography
            variant="h5"
            fontWeight={700}
            gutterBottom
            data-testid="workspace-login-name"
          >
            {t('auth.tenantWorkspaceOf', { name: brandedTenant.name })}
          </Typography>
        )}
        <Typography variant="h4" fontWeight={700} gutterBottom>
          {t('app.title')}
        </Typography>

        {/* Tenant blocked (suspended/deleted) — no sign-in flows at all */}
        {tenantBlocked && (
          <Box>
            <Alert severity="error" sx={{ mb: 3, textAlign: 'left' }}>
              {t('auth.tenantBlocked', { status: brandedTenant?.status ?? '' })}
            </Alert>
          </Box>
        )}

        {/* Host-derived tenant active but sign-in not configured */}
        {!tenantBlocked && tenantSignInUnavailable && (
          <Box>
            <Alert severity="warning" sx={{ mb: 3, textAlign: 'left' }}>
              {t('auth.tenantSignInUnavailable')}
            </Alert>
          </Box>
        )}

        {/* Workspace-address step: resolving the entry slug, or the
            "find your workspace" card when nothing is bound yet */}
        {effectivePhase === 'resolving' && (
          <Box mt={4}>
            <CircularProgress aria-label={t('app.loading')} />
          </Box>
        )}
        {effectivePhase === 'find' && renderFindWorkspaceForm()}

        {/* Address-bound workspace that cannot be signed in to — recovery
            state only (no password form is ever offered for it). */}
        {effectivePhase === 'recovery' && renderRecovery()}

        {showSignInFlows && (
          selection ? renderWorkspaceChooser() : (
          <>
            {/* Primary: email + password (platform accounts, tenancy on) */}
            {passwordSignInAvailable && (
              <Box>
                {emailNotVerified ? renderEmailNotVerified() : renderPasswordForm()}
                {hasOidcProvider && (
                  <Divider sx={{ my: 2 }}>{t('auth.or')}</Divider>
                )}
              </Box>
            )}

            {/* OIDC sign-in — shown whenever a user-scope provider is
                configured, never a gate (password sign-in works without it) */}
            {hasOidcProvider && (
              <Box>
                {!passwordSignInAvailable && (
                  <Typography variant="body1" color="text.secondary" mb={4}>
                    {t('auth.loginWith')}
                  </Typography>
                )}
                <Button
                  variant={passwordSignInAvailable ? 'outlined' : 'contained'}
                  size="large"
                  fullWidth
                  onClick={login}
                >
                  {t('auth.loginWithProvider', { provider: providerName })}
                </Button>
              </Box>
            )}

            {/* Nothing configured on this deployment (tenancy off) — the
                setup wizard is gone; OIDC is configured post-sign-in via
                System Config, so explain the dead end instead */}
            {noSignInAvailable && (
              <Alert severity="info" sx={{ mb: 3, textAlign: 'left' }}>
                {t('auth.noSignInAvailable')}
              </Alert>
            )}
          </>
          )
        )}

        {/* Direct platform-user sign-in is the default; the workspace-address
            finder is an explicit option, never a gate. */}
        {multiTenancyEnabled &&
          effectivePhase === 'card' &&
          brandedTenant === null && (
            <Box mt={3}>
              <Link
                component="button"
                variant="body2"
                color="text.secondary"
                underline="hover"
                onClick={() => setPhase('find')}
                data-testid="open-workspace-finder"
              >
                {t('auth.workspaceLogin.useWorkspaceAddress')}
              </Link>
            </Box>
          )}

        {/* Switch-workspace escape hatch (FIX-20261001-235247): shown on
            every bound-workspace sign-in state — address-resolved card
            (root included) and host-derived tenants alike.  Clears the
            remembered workspace, the tab binding AND the host-derived
            store tenant, then lands on the finder. */}
        {canSwitchWorkspace && (
          <Box mt={3}>
            <Link
              component="button"
              variant="body2"
              color="text.secondary"
              underline="hover"
              onClick={handleSwitchWorkspace}
              data-testid="switch-workspace-link"
            >
              {t('auth.findWorkspace.notYourWorkspace')}
            </Link>
          </Box>
        )}

        {/* Sign-up entry (multi-tenancy on; hidden when the tenant is blocked) */}
        {multiTenancyEnabled && !tenantBlocked && (
          <Box mt={3}>
            <Typography variant="body2" color="text.secondary" component="span">
              {t('auth.noWorkspaceYet')}{' '}
            </Typography>
            <Link
              component={RouterLink}
              to="/signup"
              variant="body2"
              data-testid="signup-entry-link"
            >
              {t('auth.createWorkspace')}
            </Link>
          </Box>
        )}

        {/* Super admin break-glass entry (Phase 11 task 11.6) — the
            discreet platform-admin expansion was REMOVED from tenant and
            legacy workspaces: the break-glass account is available ONLY
            at the ROOT workspace (the entered/resolved workspace is
            `root`, or the tenancy-off deployment which IS the root
            workspace).  First-run bootstrap and disaster recovery path
            only; the workspace-address flow is otherwise identical. */}
        {superAdminEnabled && isRootWorkspace && (
          <Box mt={3}>
            {!showSuperAdminForm ? (
              <Link
                component="button"
                variant="body2"
                color="text.secondary"
                underline="hover"
                onClick={() => setShowSuperAdminForm(true)}
                data-testid="super-admin-entry"
              >
                {t('auth.platformAdminSignIn')}
              </Link>
            ) : (
              renderSuperAdminForm()
            )}
          </Box>
        )}
      </Paper>
    </Container>
  )

  /** AWS-style workspace finder: enter a workspace address to sign in to. */
  function renderFindWorkspaceForm() {
    const candidate = extractSlugCandidate(workspaceInput)
    return (
      <Box data-testid="workspace-finder-form" sx={{ textAlign: 'left' }}>
        <Typography variant="body1" color="text.secondary" mb={2}>
          {t('auth.findWorkspace.subtitle')}
        </Typography>
        {findError && (
          <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }} data-testid="workspace-find-error">
            {findError}
          </Alert>
        )}
        <TextField
          label={t('auth.findWorkspace.addressLabel')}
          placeholder={t('auth.findWorkspace.addressPlaceholder')}
          value={workspaceInput}
          onChange={(e) => setWorkspaceInput(e.target.value)}
          fullWidth
          margin="normal"
          autoComplete="off"
          autoFocus
          helperText={
            workspaceInput.includes('.')
              ? t('auth.findWorkspace.slugHint', { slug: candidate })
              : undefined
          }
          onKeyDown={(e) => {
            if (e.key === 'Enter') void handleFindWorkspace()
          }}
          data-testid="workspace-address-input"
        />
        <FormControlLabel
          control={
            <Checkbox
              checked={rememberWorkspace}
              onChange={(e) => setRememberWorkspace(e.target.checked)}
              data-testid="remember-workspace-checkbox"
            />
          }
          label={t('auth.findWorkspace.remember')}
        />
        <Button
          variant="contained"
          fullWidth
          disabled={lookingUp || candidate === ''}
          onClick={() => { void handleFindWorkspace(); }}
          sx={{ mt: 1 }}
          data-testid="find-workspace-submit"
        >
          {lookingUp ? t('auth.findWorkspace.lookup') : t('auth.findWorkspace.continue')}
        </Button>
        {/* The reported dead end: a user who does not know the address can
            still sign in against the account and reach the workspace. */}
        <Box mt={2}>
          <Link
            component="button"
            variant="body2"
            color="text.secondary"
            underline="hover"
            onClick={handleForgotWorkspace}
            data-testid="forgot-workspace-link"
          >
            {t('auth.workspaceLogin.forgotWorkspace')}
          </Link>
        </Box>
      </Box>
    )
  }

  /**
   * Recovery state for an address-bound workspace that cannot be signed in
   * to (unknown, or suspended/deleted).  No credential form is offered; the
   * visitor is routed to sign in elsewhere.
   */
  function renderRecovery() {
    if (recovery === null) return null
    const failed = recovery.failed === true
    const unavailable = recovery.tenant !== null && recovery.tenant.status !== 'active'
    const titleKey = failed
      ? 'auth.workspaceLogin.recovery.lookupFailedTitle'
      : unavailable
        ? 'auth.workspaceLogin.recovery.unavailableTitle'
        : 'auth.workspaceLogin.recovery.notFoundTitle'
    const bodyKey = failed
      ? 'auth.workspaceLogin.recovery.lookupFailedBody'
      : unavailable
        ? 'auth.workspaceLogin.recovery.unavailableBody'
        : 'auth.workspaceLogin.recovery.notFoundBody'
    return (
      <Box data-testid="workspace-recovery" sx={{ textAlign: 'left', mt: 2 }}>
        <Alert severity="warning" sx={{ mb: 2, textAlign: 'left' }}>
          <strong>{t(titleKey)}</strong>
          <div>
            {t(bodyKey, {
              slug: recovery.slug,
              status: recovery.tenant?.status ?? '',
            })}
          </div>
        </Alert>
        <Button
          component={RouterLink}
          to="/login"
          variant="contained"
          fullWidth
          data-testid="workspace-recovery-signin-elsewhere"
        >
          {t('auth.workspaceLogin.recovery.signInElsewhere')}
        </Button>
        <Button component={RouterLink} to="/signup" fullWidth sx={{ mt: 1 }}>
          {t('auth.createWorkspace')}
        </Button>
      </Box>
    )
  }

  /**
   * Post-credential workspace chooser (multi-membership accounts).  Only the
   * short-lived selection credential is held here; the chosen workspace is
   * exchanged server-side for a tenant-bound session.
   */
  function renderWorkspaceChooser() {
    if (selection === null) return null
    return (
      <Box data-testid="workspace-chooser" sx={{ textAlign: 'left' }}>
        <Typography variant="h6" fontWeight={700} gutterBottom>
          {t('auth.workspaceChooser.title')}
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {t('auth.workspaceChooser.subtitle')}
        </Typography>
        {selectionError && (
          <Alert
            severity="error"
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="workspace-chooser-error"
          >
            {selectionError}
          </Alert>
        )}
        <List disablePadding>
          {selection.workspaces.map((ws) => (
            <ListItem key={ws.tenant_id} disableGutters sx={{ mb: 0.5 }}>
              <ListItemButton
                onClick={() => {
                  void completeWorkspaceSelection(
                    selection.selection_token,
                    ws.tenant_slug,
                  )
                }}
                disabled={selectingWorkspace !== null}
                sx={{ borderRadius: 1 }}
                data-testid={`workspace-option-${ws.tenant_slug}`}
              >
                <ListItemText
                  primary={
                    <>
                      {ws.tenant_name}
                      {ws.is_default && (
                        <Chip
                          size="small"
                          label={t('auth.tenantPicker.default')}
                          sx={{ ml: 1 }}
                        />
                      )}
                    </>
                  }
                  secondary={`${t(ROLE_KEY[ws.your_role])} · /${ws.tenant_slug}`}
                />
                {selectingWorkspace === ws.tenant_slug && (
                  <CircularProgress size={18} />
                )}
              </ListItemButton>
            </ListItem>
          ))}
        </List>
        <Button
          fullWidth
          sx={{ mt: 2 }}
          onClick={() => {
            setSelection(null)
            setSelectionError(null)
          }}
          data-testid="workspace-chooser-back"
        >
          {t('auth.workspaceChooser.backToSignIn')}
        </Button>
      </Box>
    )
  }

  /**
   * Distinct, actionable sign-in refusal for a correct password on an
   * unverified account. It withholds every workspace surface (no dashboard,
   * no account settings) and offers resend + the check-email route. Nothing
   * here writes a token.
   */
  function renderEmailNotVerified() {
    const refusal = emailNotVerified
    if (!refusal) return null
    const showResendOutcome = resend.outcome !== null && resend.status !== null
    return (
      <Box data-testid="email-not-verified-panel" sx={{ textAlign: 'left' }}>
        <Alert severity="warning" icon={false} sx={{ mb: 2, textAlign: 'left' }}>
          <Typography variant="h6" fontWeight={700} gutterBottom>
            {t('verification.signInRefusal.title')}
          </Typography>
          <Typography variant="body2">
            {t('verification.signInRefusal.subtitle', { email: refusal.email })}
          </Typography>
        </Alert>

        <Alert severity="info" sx={{ mb: 2 }}>
          <strong>{t('verification.signInRefusal.notWrongPassword')}</strong>
          <div>{t('verification.signInRefusal.notWrongPasswordBody')}</div>
        </Alert>

        <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
          {t('verification.signInRefusal.whatToDo')}
        </Typography>
        <Box component="ol" sx={{ pl: 3, m: 0, mb: 2 }}>
          <Typography component="li" variant="body2" sx={{ mb: 0.5 }}>
            {t('verification.signInRefusal.step1')}
          </Typography>
          <Typography component="li" variant="body2" sx={{ mb: 0.5 }}>
            {t('verification.signInRefusal.step2')}
          </Typography>
          <Typography component="li" variant="body2">
            {t('verification.signInRefusal.step3')}
          </Typography>
        </Box>

        {showResendOutcome && (
          <Alert
            severity={resend.outcome === 'unconfirmed' ? 'warning' : 'error'}
            sx={{ mb: 2 }}
            data-testid="signin-resend-outcome"
            data-outcome={resend.outcome ?? undefined}
          >
            <strong>
              {t(`verification.resend.outcome.${resend.outcome}.title`)}
            </strong>
            <div>
              {t(`verification.resend.outcome.${resend.outcome}.body`, {
                email: refusal.email,
              })}
            </div>
          </Alert>
        )}

        {resend.throttled && (
          <Alert
            severity="warning"
            sx={{ mb: 2 }}
            data-testid="signin-resend-throttled"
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
          <Alert severity="error" sx={{ mb: 2 }} data-testid="signin-resend-error">
            {t('verification.resend.failed')}
          </Alert>
        )}

        {refusal.resend_available && (
          <Button
            variant="outlined"
            fullWidth
            onClick={() => void resend.resend()}
            disabled={!resend.canResend}
            startIcon={resend.sending ? <CircularProgress size={16} /> : undefined}
            data-testid="signin-resend-button"
          >
            {resend.sending
              ? t('verification.resend.sending')
              : t('verification.resend.action')}
          </Button>
        )}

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

        <Alert severity="info" sx={{ my: 2 }}>
          <strong>{t('verification.signInRefusal.resetWontUnlockTitle')}</strong>
          <div>{t('verification.signInRefusal.resetWontUnlockBody')}</div>
        </Alert>

        <Button
          component={RouterLink}
          to="/check-email"
          state={{ email: refusal.email }}
          variant="outlined"
          fullWidth
          sx={{ mb: 1 }}
          data-testid="signin-open-check-email"
        >
          {t('verification.signInRefusal.openCheckEmail')}
        </Button>
        <Button
          fullWidth
          onClick={handleBackToSignInForm}
          data-testid="signin-refusal-back"
        >
          {t('verification.signInRefusal.backToSignIn')}
        </Button>
      </Box>
    )
  }

  function renderPasswordForm() {
    return (
      <Box data-testid="password-signin-form">
        {forgotWorkspace && (
          <Alert
            severity="info"
            sx={{ mb: 2, textAlign: 'left' }}
            data-testid="forgot-workspace-notice"
          >
            {t('auth.workspaceLogin.forgotWorkspaceNotice')}
          </Alert>
        )}
        {signInError && (
          <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
            {signInError}
          </Alert>
        )}        <TextField
          label={t('auth.email')}
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          fullWidth
          margin="normal"
          autoComplete="email"
          data-testid="login-email-input"
        />
        <TextField
          label={t('auth.password')}
          type="password"
          value={signInPassword}
          onChange={(e) => setSignInPassword(e.target.value)}
          fullWidth
          margin="normal"
          autoComplete="current-password"
          onKeyDown={(e) => {
            if (e.key === 'Enter') void handlePasswordSignIn()
          }}
        />
        {/* Forgot-password entry — shown only on the platform password form
            (never on a blocked / sign-in-unavailable workspace). The
            deployment-level reset-mail note is identical for every visitor. */}
        <Box
          sx={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 2,
            mt: 0.5,
          }}
        >
          {/* "Forgot the workspace?" — sign in against the account alone and
              reach the chooser (multi-membership) or enter directly (one). */}
          <Link
            component="button"
            variant="body2"
            color="text.secondary"
            underline="hover"
            onClick={handleForgotWorkspace}
            data-testid="forgot-workspace-link"
          >
            {t('auth.workspaceLogin.forgotWorkspace')}
          </Link>
          <Link
            component={RouterLink}
            to="/forgot-password"
            variant="body2"
            data-testid="forgot-password-link"
          >
            {t('passwordReset.forgotLink')}
          </Link>
        </Box>
        {resetCapability?.email_available === false && (
          <PlatformEmailAvailabilityNotice
            availability={resetCapability.email_status}
            context="password_reset"
            sx={{ mt: 1.5, textAlign: 'left' }}
          />
        )}
        <Button
          variant="contained"
          fullWidth
          disabled={signingIn || !email || !signInPassword}
          onClick={() => { void handlePasswordSignIn(); }}
          sx={{ mt: 2 }}
          data-testid="login-password-submit"
        >
          {signingIn ? t('auth.loggingIn') : t('auth.login')}
        </Button>
      </Box>
    )
  }

  function renderSuperAdminForm() {
    return (
      <Box data-testid="super-admin-form">
        {!hasOidcProvider && (
          <Alert severity="info" sx={{ mb: 2, textAlign: 'left' }}>
            {t('auth.superAdminInfo')}
          </Alert>
        )}
        {loginError && (
          <Alert severity="error" sx={{ mb: 2, textAlign: 'left' }}>
            {loginError}
          </Alert>
        )}
        <TextField
          label={t('auth.username')}
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          fullWidth
          margin="normal"
          autoComplete="username"
        />
        <TextField
          label={t('auth.password')}
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          fullWidth
          margin="normal"
          autoComplete="current-password"
          onKeyDown={(e) => {
            if (e.key === 'Enter') void handleSuperAdminLogin()
          }}
        />
        <Button
          variant="contained"
          fullWidth
          disabled={loggingIn || !username || !password}
          onClick={() => { void handleSuperAdminLogin(); }}
          sx={{ mt: 2 }}
        >
          {loggingIn ? t('auth.loggingIn') : t('auth.login')}
        </Button>
        <Button
          fullWidth
          onClick={() => { setShowSuperAdminForm(false); setLoginError(null) }}
          sx={{ mt: 1 }}
          size="small"
        >
          {t('app.back')}
        </Button>
      </Box>
    )
  }
}

/** Extract a human-readable message from a login API failure. */
function extractLoginErrorMessage(err: unknown, fallback: string): string {
  // Prefer the server's structured detail over Axios's generic
  // "Request failed with status code 401" so the refusal stays actionable.
  if (typeof err === 'object' && err !== null && 'response' in err) {
    const detail = (err as { response?: { data?: { detail?: string } } }).response?.data?.detail
    if (typeof detail === 'string' && detail !== '') return detail
  }
  if (err instanceof Error && err.message) return err.message
  return fallback
}
