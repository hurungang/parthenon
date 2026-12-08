import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  Grid,
  IconButton,
  Paper,
  Radio,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material'
import BlockIcon from '@mui/icons-material/Block'
import HelpOutlineIcon from '@mui/icons-material/HelpOutline'
import LoginIcon from '@mui/icons-material/Login'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import {
  createBuiltInIdentity,
  listAgentIdentities,
  TENANT_USAGE_QUERY_KEY,
} from '../../api/agentIdentityApi'
import { getTenantUsage } from '../../api/tenantApi'
import QuotaBlockedAlert from '../tenant/QuotaBlockedAlert'
import type { AgentIdentity, CreateAndAssignResult, TenantUsageRead } from '../../types'
import { invalidateIdentityAndUsage } from '../../utils/identityQueries'

type CreateMode = 'provider' | 'built_in'

interface AgentIdentityDialogProps {
  open: boolean
  onClose: () => void
  /**
   * Invoked after a successful creation. The OAuth path passes the provisioned
   * identity as a create-and-assign result; the built-in path passes nothing.
   */
  onSaved: (result?: CreateAndAssignResult) => Promise<void>
}

/** Client-side name rules mirror the create dialog contract (max 40 chars). */
const IDENTITY_NAME_PATTERN = /^[a-z0-9][a-z0-9-]*$/
const IDENTITY_NAME_MAX_LENGTH = 40

/**
 * Two-mode create dialog for AgentIdentity.
 *
 * - **Connect a provider** — the existing OAuth authorization-code popup flow,
 *   unchanged.
 * - **Built-in identity** — a provider-free, token-free principal. A single
 *   informational bar states the limitations and offers a help dialog with
 *   the factual difference versus a provider-backed identity. No "evaluation
 *   vs production" framing.
 *
 * Follows the Dialog Error Handling Standard: unknown-typed error state,
 * cleared on open/close, structured quota alert rendered first in the content.
 */
export function AgentIdentityDialog({
  open,
  onClose,
  onSaved,
}: AgentIdentityDialogProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [mode, setMode] = useState<CreateMode>('provider')
  const [name, setName] = useState('')
  const [nameTouched, setNameTouched] = useState(false)
  const [creating, setCreating] = useState(false)
  const [limitationsOpen, setLimitationsOpen] = useState(false)
  const [oauthInitiating, setOauthInitiating] = useState(false)
  const popupRef = useRef<Window | null>(null)
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  // Only fetched when the built-in branch is open — the provider flow must
  // not issue any extra request (it stays byte-identical).
  const { data: identities } = useQuery<AgentIdentity[]>({
    queryKey: ['agents', 'identities', 'create-name-check'],
    queryFn: () => listAgentIdentities(),
    enabled: open && mode === 'built_in',
    retry: false,
  })

  const { data: usage } = useQuery<TenantUsageRead>({
    queryKey: TENANT_USAGE_QUERY_KEY,
    queryFn: getTenantUsage,
    enabled: open && mode === 'built_in',
    retry: false,
  })

  useEffect(() => {
    if (open) {
      setDialogError(null)
      setOauthInitiating(false)
      setCreating(false)
      setMode('provider')
      setName('')
      setNameTouched(false)
    }
    return () => {
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current)
      if (popupRef.current && !popupRef.current.closed) popupRef.current.close()
    }
  }, [open])

  const handleOAuthSignIn = async () => {
    try {
      setDialogError(null)
      setOauthInitiating(true)

      // Get authorization URL from backend
      const { data } = await apiClient.get<{ authorization_url: string }>(
        '/agents/identities/oauth/authorize',
      )

      // Open the authorization URL in a popup window
      const popup = window.open(
        data.authorization_url,
        'agentOAuth',
        'width=600,height=700,menubar=no,toolbar=no,location=yes,status=no',
      )
      popupRef.current = popup

      // Listen for postMessage from the callback page
      const messageHandler = async (event: MessageEvent) => {
        if (event.origin !== window.location.origin) return
        if (event.data?.type === 'AGENT_OAUTH_SUCCESS') {
          window.removeEventListener('message', messageHandler)
          if (pollIntervalRef.current) clearInterval(pollIntervalRef.current)
          setOauthInitiating(false)
          const identity = event.data.identity as { id?: string; name?: string } | undefined
          await invalidateIdentityAndUsage(queryClient)
          await onSaved(
            identity?.id
              ? { id: identity.id, label: identity.name ?? identity.id }
              : undefined,
          )
          onClose() // Close dialog after successful creation
        } else if (event.data?.type === 'AGENT_OAUTH_ERROR') {
          window.removeEventListener('message', messageHandler)
          if (pollIntervalRef.current) clearInterval(pollIntervalRef.current)
          setOauthInitiating(false)
          const desc =
            event.data.errorDescription ??
            event.data.error ??
            t('agents.identities.oauthErrorFallback')
          setDialogError(new Error(desc))
        }
      }
      window.addEventListener('message', messageHandler)

      // Fallback: also poll for popup closure in case the callback page doesn't postMessage
      pollIntervalRef.current = setInterval(() => {
        if (popup && popup.closed) {
          window.removeEventListener('message', messageHandler)
          if (pollIntervalRef.current) clearInterval(pollIntervalRef.current)
          setOauthInitiating(false)
        }
      }, 500)
    } catch (err) {
      setOauthInitiating(false)
      setDialogError(err)
    }
  }

  // ── Built-in name validation ─────────────────────────────────────────────

  const builtInUsed =
    typeof usage?.builtin_agent_identities === 'number'
      ? usage.builtin_agent_identities
      : null
  const builtInLimit =
    typeof usage?.max_builtin_agent_identities === 'number'
      ? usage.max_builtin_agent_identities
      : null
  const atLimit =
    builtInUsed !== null && builtInLimit !== null && builtInUsed >= builtInLimit

  const nameConflict = (value: string, excludeId?: string): boolean =>
    (identities ?? []).some(
      (identity) =>
        identity.id !== excludeId &&
        identity.name.toLowerCase() === value.toLowerCase(),
    )

  const nameError = (value: string, excludeId?: string): string | null => {
    const trimmed = value.trim()
    if (!trimmed) return 'agents.identities.nameRequired'
    if (trimmed.length > IDENTITY_NAME_MAX_LENGTH) return 'agents.identities.nameTooLong'
    if (!IDENTITY_NAME_PATTERN.test(trimmed)) return 'agents.identities.nameCharset'
    if (nameConflict(trimmed, excludeId)) return 'agents.identities.nameConflict'
    return null
  }

  const currentNameError = nameTouched ? nameError(name) : null
  const canCreateBuiltIn =
    !atLimit && !creating && nameError(name) === null

  const handleCreateBuiltIn = async () => {
    setNameTouched(true)
    if (nameError(name)) return
    try {
      setCreating(true)
      setDialogError(null)
      await createBuiltInIdentity({
        name: name.trim(),
        identity_kind: 'built_in',
      })
      await invalidateIdentityAndUsage(queryClient)
      await onSaved()
      onClose()
    } catch (err) {
      // A name race (created elsewhere since the list was fetched) is a
      // field-level problem: surface it as the inline uniqueness message.
      if ((err as { response?: { status?: number } })?.response?.status === 409) {
        setNameTouched(true)
        setDialogError(
          new Error(
            t('agents.identities.nameConflict', { name: name.trim() }),
          ),
        )
      } else {
        setDialogError(err)
      }
    } finally {
      setCreating(false)
    }
  }

  const closeDialog = () => {
    onClose()
    setDialogError(null)
  }

  const goToProviderConfig = () => {
    closeDialog()
    navigate('/system/identity-providers')
  }

  const optionCard = (
    value: CreateMode,
    titleKey: string,
    descriptionKey: string,
    chip: { label: string; color: 'success' | 'secondary' } | null,
    extraKey?: string,
  ) => {
    const selected = mode === value
    return (
      <Paper
        variant="outlined"
        onClick={() => {
          setMode(value)
          setNameTouched(false)
        }}
        sx={{
          p: 1.5,
          mb: 1.25,
          cursor: 'pointer',
          borderColor: selected ? 'primary.main' : 'divider',
          bgcolor: selected ? 'action.hover' : 'background.paper',
          boxShadow: selected ? 2 : 0,
        }}
      >
        <Box display="flex" alignItems="center" gap={1} flexWrap="wrap">
          <Radio
            checked={selected}
            value={value}
            size="small"
            inputProps={{ 'aria-label': t(titleKey) }}
          />
          <Typography fontWeight={600}>{t(titleKey)}</Typography>
          {chip && <Chip size="small" color={chip.color} label={t(chip.label)} />}
        </Box>
        <Typography variant="body2" color="text.secondary" sx={{ pl: 4.5 }}>
          {t(descriptionKey)}
        </Typography>
        {extraKey && (
          <Typography variant="caption" color="primary" sx={{ pl: 4.5, fontWeight: 500 }}>
            {t(extraKey)}
          </Typography>
        )}
      </Paper>
    )
  }

  return (
    <Dialog open={open} onClose={closeDialog} maxWidth="lg" fullWidth>
      <DialogTitle>
        {t('agents.identities.createTitle')}
        <Typography variant="body2" color="text.secondary" mt={0.5}>
          {t('agents.identities.subtitle')}
        </Typography>
      </DialogTitle>

      <DialogContent dividers>
        {dialogError != null && (
          <QuotaBlockedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}

        <Typography variant="body2" fontWeight={600} mb={1}>
          {t('agents.identities.createKindQuestion')}
        </Typography>

        {optionCard(
          'provider',
          'agents.identities.createProviderOptionTitle',
          'agents.identities.createProviderOptionDesc',
          null,
        )}

        {optionCard(
          'built_in',
          'agents.identities.createBuiltInOptionTitle',
          'agents.identities.createBuiltInOptionDesc',
          null,
        )}

        {mode === 'provider' && (
          <Box display="flex" flexDirection="column" gap={2} pt={1}>
            <Typography variant="body2" color="text.secondary">
              {t('agents.identities.oauthInstructions')}
            </Typography>

            <Button
              variant="contained"
              startIcon={<LoginIcon />}
              onClick={handleOAuthSignIn}
              disabled={oauthInitiating}
              size="large"
            >
              {oauthInitiating
                ? t('agents.identities.oauthPending')
                : t('agents.identities.signInAsAgent')}
            </Button>

            <Typography variant="caption" color="text.secondary">
              {t('agents.identities.oauthNote')}
            </Typography>
          </Box>
        )}

        {mode === 'built_in' && (
          <Box pt={1}>
            <Alert
              severity="info"
              sx={{ py: 0.5 }}
              action={
                <Tooltip title={t('agents.identities.builtInLimitationsHelp')}>
                  <IconButton
                    size="small"
                    aria-label={t('agents.identities.builtInLimitationsHelp')}
                    onClick={() => setLimitationsOpen(true)}
                    data-testid="built-in-limitations-help"
                  >
                    <HelpOutlineIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              }
            >
              <Typography variant="body2" fontWeight={600}>
                {t('agents.identities.builtInLimitationsTitle')}
              </Typography>
            </Alert>

            {/* Pre-emptive quota panel, derived from tenant usage. */}
            {atLimit && (
              <Box
                data-testid="identity-quota-panel"
                sx={{
                  mt: 2,
                  p: 2,
                  borderRadius: 1,
                  border: 1,
                  borderColor: 'warning.main',
                  bgcolor: 'warning.50',
                }}
              >
                <Box display="flex" alignItems="center" gap={1} mb={1}>
                  <BlockIcon color="warning" fontSize="small" />
                  <Typography variant="subtitle2" fontWeight={700} color="warning.dark">
                    {t('agents.identities.quotaPanelTitle')}
                  </Typography>
                </Box>
                <Grid container spacing={1} mb={1}>
                  {[
                    {
                      labelKey: 'quotaPanelTier',
                      value: t(`tenant.quota.tier.${usage?.tier ?? 'free'}`),
                    },
                    {
                      labelKey: 'quotaPanelLimit',
                      value: t('agents.identities.quotaPanelLimitValue', {
                        count: builtInLimit,
                      }),
                    },
                    {
                      labelKey: 'quotaPanelUsed',
                      value: t('agents.identities.quotaPanelUsedValue', {
                        used: builtInUsed,
                        limit: builtInLimit,
                      }),
                    },
                  ].map((cell) => (
                    <Grid size={{ xs: 4 }} key={cell.labelKey}>
                      <Typography
                        variant="caption"
                        color="text.secondary"
                        display="block"
                        textTransform="uppercase"
                        fontWeight={700}
                      >
                        {t(`agents.identities.${cell.labelKey}`)}
                      </Typography>
                      <Typography variant="body2" fontWeight={700}>
                        {cell.value}
                      </Typography>
                    </Grid>
                  ))}
                </Grid>
                <Typography variant="body2" mb={1.5}>
                  {t('agents.identities.quotaPanelBody', {
                    limit: builtInLimit,
                    tier: t(`tenant.quota.tier.${usage?.tier ?? 'free'}`),
                  })}
                </Typography>
                <Button size="small" variant="contained" onClick={goToProviderConfig}>
                  {t('agents.identities.connectProvider')}
                </Button>
              </Box>
            )}

            {!atLimit && (
              <>
                <Divider sx={{ my: 2 }} />
                <TextField
                  label={t('agents.identities.nameLabel')}
                  required
                  fullWidth
                  autoFocus
                  value={name}
                  placeholder={t('agents.identities.namePlaceholder')}
                  onChange={(e) => setName(e.target.value)}
                  onBlur={() => setNameTouched(true)}
                  error={!!currentNameError}
                  helperText={
                    currentNameError
                      ? t(currentNameError, { name: name.trim() })
                      : t('agents.identities.nameHint')
                  }
                  inputProps={{ maxLength: IDENTITY_NAME_MAX_LENGTH }}
                />
              </>
            )}

            {atLimit && (
              <Typography variant="caption" color="text.secondary" display="block" mt={1.5}>
                {t('agents.identities.quotaPanelBlockedHint')}
              </Typography>
            )}

            <Dialog
              open={limitationsOpen}
              onClose={() => setLimitationsOpen(false)}
              maxWidth="sm"
              fullWidth
            >
              <DialogTitle>{t('agents.identities.builtInLimitationsDialogTitle')}</DialogTitle>
              <DialogContent dividers>
                <Typography variant="body2" color="text.secondary" mb={2}>
                  {t('agents.identities.builtInLimitationsIntro')}
                </Typography>
                <Grid container spacing={2}>
                  <Grid size={{ xs: 12, sm: 6 }}>
                    <Typography variant="subtitle2" fontWeight={700} gutterBottom>
                      {t('agents.identities.limitationsBuiltInHeading')}
                    </Typography>
                    <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
                      {[
                        'limitationsBuiltInNoCredentials',
                        'limitationsBuiltInNoExternalAuth',
                        'limitationsBuiltInNoExpiry',
                        'limitationsBuiltInNoTokenHealth',
                      ].map((key) => (
                        <Typography component="li" variant="body2" key={key}>
                          {t(`agents.identities.${key}`)}
                        </Typography>
                      ))}
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 12, sm: 6 }}>
                    <Typography variant="subtitle2" fontWeight={700} gutterBottom>
                      {t('agents.identities.limitationsProviderHeading')}
                    </Typography>
                    <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
                      {[
                        'limitationsProviderCredentials',
                        'limitationsProviderExternalAuth',
                        'limitationsProviderTokenLifecycle',
                        'limitationsProviderRevocable',
                      ].map((key) => (
                        <Typography component="li" variant="body2" key={key}>
                          {t(`agents.identities.${key}`)}
                        </Typography>
                      ))}
                    </Box>
                  </Grid>
                </Grid>
                <Typography variant="body2" sx={{ mt: 2 }}>
                  {t('agents.identities.builtInLimitationsSamePermissions')}
                </Typography>
              </DialogContent>
              <DialogActions>
                <Button size="small" onClick={goToProviderConfig}>
                  {t('agents.identities.connectProvider')}
                </Button>
                <Button onClick={() => setLimitationsOpen(false)}>{t('app.close')}</Button>
              </DialogActions>
            </Dialog>
          </Box>
        )}
      </DialogContent>

      <DialogActions>
        <Box flex={1}>
          <Typography variant="caption" color="text.secondary">
            {mode === 'built_in'
              ? atLimit
                ? t('agents.identities.createBlockedFootnote')
                : t('agents.identities.createBuiltInFootnote')
              : t('agents.identities.createProviderFootnote')}
          </Typography>
        </Box>
        <Button onClick={closeDialog} disabled={creating}>
          {t('app.cancel')}
        </Button>
        {mode === 'built_in' && (
          <Button
            variant="contained"
            onClick={handleCreateBuiltIn}
            disabled={!canCreateBuiltIn}
            startIcon={creating ? <CircularProgress size={16} color="inherit" /> : undefined}
          >
            {t('agents.identities.createBuiltInSubmit')}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  )
}
