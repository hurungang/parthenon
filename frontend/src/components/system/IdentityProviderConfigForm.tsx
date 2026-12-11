import { useState } from 'react'
import {
  Box,
  Button,
  Collapse,
  FormControl,
  FormControlLabel,
  IconButton,
  InputAdornment,
  InputLabel,
  MenuItem,
  Select,
  Switch,
  TextField,
  Typography,
} from '@mui/material'
import { Visibility, VisibilityOff, ExpandMore, ExpandLess } from '@mui/icons-material'
import { useTranslation } from 'react-i18next'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import { HelpPopover } from '../common/HelpPopover'
import type { IdentityProviderConfigItem } from '../../api/systemConfigApi'
import { OIDCTestConfigModal } from './OIDCTestConfigModal'
import { OIDCTestLoginModal } from './OIDCTestLoginModal'

const PROVIDER_TYPES = [
  { value: 'oidc_generic', label: 'Generic OIDC' },
  { value: 'keycloak', label: 'Keycloak' },
  { value: 'azure_entraid', label: 'Azure EntraID' },
]

const DEFAULT_SCOPES: Record<string, string> = {
  user: 'openid profile email',
  agent: 'openid profile email offline_access',
}

// JIT default tenant role presets (FIX-20260930-075014) — exact seeded
// preset keys from backend services/tenancy/default_tenant_roles.py.
const DEFAULT_TENANT_ROLE_OPTIONS = [
  { value: 'tenant_system_admin', labelKey: 'systemConfig.identityProviders.defaultRoleTenantSystemAdmin' },
  { value: 'agent_manager', labelKey: 'systemConfig.identityProviders.defaultRoleAgentManager' },
  { value: 'agent_executor', labelKey: 'systemConfig.identityProviders.defaultRoleAgentExecutor' },
  { value: 'agent_viewer', labelKey: 'systemConfig.identityProviders.defaultRoleAgentViewer' },
]

interface IdentityProviderConfigFormProps {
  scope: 'user' | 'agent'
  currentConfig?: IdentityProviderConfigItem | null
  onSave: (data: {
    provider_type: string
    display_name: string
    issuer_url: string
    client_id: string
    client_secret?: string
    ui_client_id?: string
    public_client_id?: string
    scopes: string
    claim_mappings?: Record<string, string>
    is_enabled: boolean
    default_tenant_role?: string | null
  }) => Promise<void>
  disabled?: boolean
}

export function IdentityProviderConfigForm({
  scope,
  currentConfig,
  onSave,
  disabled = false,
}: IdentityProviderConfigFormProps) {
  const { t } = useTranslation()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()

  const [providerType, setProviderType] = useState(currentConfig?.provider_type ?? 'oidc_generic')
  const [displayName, setDisplayName] = useState(currentConfig?.display_name ?? '')
  const [issuerUrl, setIssuerUrl] = useState(currentConfig?.issuer_url ?? '')
  const [clientId, setClientId] = useState(currentConfig?.client_id ?? '')
  const [clientSecret, setClientSecret] = useState('')
  const [publicClientId, setPublicClientId] = useState(currentConfig?.public_client_id ?? currentConfig?.ui_client_id ?? '')
  const [scopes, _setScopes] = useState(currentConfig?.scopes ?? DEFAULT_SCOPES[scope])
  const [claimsMapping, setClaimsMapping] = useState(
    currentConfig?.claim_mappings
      ? Object.entries(currentConfig.claim_mappings)
          .map(([k, v]) => `${k}:${v}`)
          .join('\n')
      : '',
  )
  const [isEnabled, setIsEnabled] = useState(currentConfig?.is_enabled ?? true)
  const [defaultTenantRole, setDefaultTenantRole] = useState<string>(
    currentConfig?.default_tenant_role ?? '',
  )
  const [showSecret, setShowSecret] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [publicClientIdError, setPublicClientIdError] = useState(false)

  // Test modals
  const [testConfigOpen, setTestConfigOpen] = useState(false)
  const [testLoginOpen, setTestLoginOpen] = useState(false)

  const handleSave = async () => {
    try {
      clearDialogError()
      if (scope === 'user' && !publicClientId.trim()) {
        // USER scope requires the PUBLIC client (browser PKCE sign-in).
        setPublicClientIdError(true)
        setSaving(false)
        return
      }
      setPublicClientIdError(false)
      setSaving(true)

      const claimMappings: Record<string, string> | undefined = claimsMapping.trim()
        ? Object.fromEntries(
            claimsMapping
              .split('\n')
              .map((line) => line.trim())
              .filter(Boolean)
              .map((line) => {
                const colonIdx = line.indexOf(':')
                if (colonIdx === -1) return [line.trim(), line.trim()]
                return [line.slice(0, colonIdx).trim(), line.slice(colonIdx + 1).trim()]
              }),
          )
        : undefined

      await onSave({
        provider_type: providerType,
        display_name: displayName || `${scope === 'user' ? 'User' : 'Agent'} Provider`,
        issuer_url: issuerUrl,
        client_id: clientId,
        client_secret: clientSecret || undefined,
        // ui_client_id is only meaningful for the USER scope (frontend PKCE
        // sign-in) — never sent for agents.
        public_client_id: scope === 'user' ? publicClientId || undefined : undefined,
        scopes,
        claim_mappings: claimMappings,
        is_enabled: isEnabled,
        default_tenant_role:
          scope === 'user' ? defaultTenantRole || null : null,
      })

      // Clear the secret field after save
      setClientSecret('')
    } catch (err) {
      setDialogError(err)
    } finally {
      setSaving(false)
    }
  }

  const isConfigured = !!currentConfig

  return (
    <Box>
      {dialogError != null && (
        <Box mb={2}>
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('systemConfig.identityProviders.saveError')} />
        </Box>
      )}

      <Box display="flex" justifyContent="space-between" alignItems="center" mb={2}>
        <Box display="flex" alignItems="center" gap={1}>
          <Typography variant="h6">
            {t(`systemConfig.identityProviders.${scope === 'user' ? 'userProvider' : 'agentProvider'}`)}
          </Typography>
          <Box
            sx={{
              px: 1,
              py: 0.25,
              borderRadius: 1,
              fontSize: '0.75rem',
              fontWeight: 500,
              bgcolor: isConfigured ? 'success.light' : 'grey.300',
              color: isConfigured ? 'success.contrastText' : 'text.secondary',
            }}
          >
            {t(`systemConfig.identityProviders.${isConfigured ? 'configured' : 'notConfigured'}`)}
          </Box>
        </Box>
        <FormControlLabel
          control={
            <Switch
              checked={isEnabled}
              onChange={(e) => setIsEnabled(e.target.checked)}
              disabled={disabled}
            />
          }
          label={t('systemConfig.identityProviders.enableToggle')}
        />
      </Box>

      <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={2}>
        <FormControl fullWidth disabled={disabled}>
          <InputLabel>{t('systemConfig.identityProviders.providerType')}</InputLabel>
          <Select
            value={providerType}
            label={t('systemConfig.identityProviders.providerType')}
            onChange={(e) => setProviderType(e.target.value)}
          >
            {PROVIDER_TYPES.map((pt) => (
              <MenuItem key={pt.value} value={pt.value}>
                {pt.label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        {scope === 'user' && (
          <FormControl fullWidth disabled={disabled}>
            <InputLabel>{t('systemConfig.identityProviders.defaultRoleLabel')}</InputLabel>
            <Select
              value={defaultTenantRole}
              label={t('systemConfig.identityProviders.defaultRoleLabel')}
              onChange={(e) => setDefaultTenantRole(e.target.value)}
            >
              <MenuItem value="">
                {t('systemConfig.identityProviders.defaultRoleNone')}
              </MenuItem>
              {DEFAULT_TENANT_ROLE_OPTIONS.map((opt) => (
                <MenuItem key={opt.value} value={opt.value}>
                  {t(opt.labelKey)}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}

        <TextField
          label={t('app.name')}
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          disabled={disabled}
          placeholder={scope === 'user' ? 'User Provider' : 'Agent Provider'}
        />

        <TextField
          label={t('systemConfig.identityProviders.issuerUrl')}
          value={issuerUrl}
          onChange={(e) => setIssuerUrl(e.target.value)}
          disabled={disabled}
          required
          type="url"
          sx={{ gridColumn: { xs: '1', sm: 'span 2' } }}
        />

        <Box sx={{ gridColumn: { xs: '1', sm: 'span 2' } }} display="flex" alignItems="center" gap={1}>
          <TextField
            label={t('systemConfig.identityProviders.scopes')}
            value={scopes}
            disabled
            fullWidth
          />
          <HelpPopover
            ariaLabel={t('common.help')}
            title={t('systemConfig.identityProviders.scopes')}
            testId={`idp-${scope}-scopes-help`}
          >
            <Typography component="p" variant="body2">
              {t('systemConfig.identityProviders.scopesFixedHint')}
            </Typography>
          </HelpPopover>
        </Box>
      </Box>

      {scope === 'user' ? (
        <>
          {/* Public client — used by the browser sign-in (PKCE, no secret) */}
          <Box mt={2} p={2} border={1} borderColor="divider" borderRadius={1}>
            <Box display="flex" alignItems="center" gap={0.5} mb={2}>
              <Typography variant="subtitle2">
                {t('systemConfig.identityProviders.publicClientSection')}
              </Typography>
              <HelpPopover
                ariaLabel={t('common.help')}
                title={t('systemConfig.identityProviders.publicClientSection')}
                testId="idp-public-client-help"
              >
                <Typography component="p" variant="body2">
                  {t('systemConfig.identityProviders.publicClientHint')}
                </Typography>
                <Typography component="p" variant="body2">
                  {t('systemConfig.identityProviders.uiClientIdHint')}
                </Typography>
              </HelpPopover>
            </Box>
            <TextField
              label={t('systemConfig.identityProviders.uiClientId')}
              value={publicClientId}
              onChange={(e) => {
                setPublicClientId(e.target.value)
                if (e.target.value.trim()) setPublicClientIdError(false)
              }}
              disabled={disabled}
              required
              error={publicClientIdError}
              helperText={
                publicClientIdError
                  ? t('systemConfig.identityProviders.uiClientIdRequired')
                  : undefined
              }
              placeholder="parthenon-api-ui"
              fullWidth
            />
          </Box>

          {/* Confidential client — used by backend services */}
          <Box mt={2} p={2} border={1} borderColor="divider" borderRadius={1}>
            <Box display="flex" alignItems="center" gap={0.5} mb={2}>
              <Typography variant="subtitle2">
                {t('systemConfig.identityProviders.confidentialSection')}
              </Typography>
              <HelpPopover
                ariaLabel={t('common.help')}
                title={t('systemConfig.identityProviders.confidentialSection')}
                testId="idp-confidential-client-help"
              >
                <Typography component="p" variant="body2">
                  {t('systemConfig.identityProviders.confidentialClientHint')}
                </Typography>
                <Typography component="p" variant="body2">
                  {t('systemConfig.identityProviders.clientIdHint')}
                </Typography>
                <Typography component="p" variant="body2">
                  {t('systemConfig.identityProviders.clientSecretHint')}
                </Typography>
              </HelpPopover>
            </Box>
            <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={2}>
              <TextField
                label={t('systemConfig.identityProviders.clientId')}
                value={clientId}
                onChange={(e) => setClientId(e.target.value)}
                disabled={disabled}
              />
              <TextField
                label={t('systemConfig.identityProviders.clientSecret')}
                value={clientSecret}
                onChange={(e) => setClientSecret(e.target.value)}
                disabled={disabled}
                type={showSecret ? 'text' : 'password'}
                placeholder={currentConfig?.has_client_secret ? '(configured)' : ''}
                InputProps={{
                  endAdornment: (
                    <InputAdornment position="end">
                      <IconButton onClick={() => setShowSecret(!showSecret)} edge="end" size="small">
                        {showSecret ? <VisibilityOff /> : <Visibility />}
                      </IconButton>
                    </InputAdornment>
                  ),
                }}
              />
            </Box>
          </Box>
        </>
      ) : (
        /* Agent scope: single client — ui_client_id is never used for agents */
        <Box mt={2} p={2} border={1} borderColor="divider" borderRadius={1}>
          <Box display="flex" alignItems="center" gap={0.5} mb={2}>
            <Typography variant="subtitle2">
              {t('systemConfig.identityProviders.agentClientSection')}
            </Typography>
            <HelpPopover
              ariaLabel={t('common.help')}
              title={t('systemConfig.identityProviders.agentClientSection')}
              testId="idp-agent-client-help"
            >
              <Typography component="p" variant="body2">
                {t('systemConfig.identityProviders.agentClientHint')}
              </Typography>
            </HelpPopover>
          </Box>
          <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={2}>
            <TextField
              label={t('systemConfig.identityProviders.clientIdAgent')}
              value={clientId}
              onChange={(e) => setClientId(e.target.value)}
              disabled={disabled}
            />
            <TextField
              label={t('systemConfig.identityProviders.clientSecretAgent')}
              value={clientSecret}
              onChange={(e) => setClientSecret(e.target.value)}
              disabled={disabled}
              type={showSecret ? 'text' : 'password'}
              placeholder={currentConfig?.has_client_secret ? '(configured)' : ''}
              InputProps={{
                endAdornment: (
                  <InputAdornment position="end">
                    <IconButton onClick={() => setShowSecret(!showSecret)} edge="end" size="small">
                      {showSecret ? <VisibilityOff /> : <Visibility />}
                    </IconButton>
                  </InputAdornment>
                ),
              }}
            />
          </Box>
        </Box>
      )}

      {/* Advanced options */}
      <Box mt={2}>
        <Box display="flex" alignItems="center" gap={1}>
          <Button
            onClick={() => setAdvancedOpen(!advancedOpen)}
            endIcon={advancedOpen ? <ExpandLess /> : <ExpandMore />}
            size="small"
          >
            {t('systemConfig.identityProviders.advancedOptions')}
          </Button>
          <HelpPopover
            ariaLabel={t('common.help')}
            title={t('systemConfig.identityProviders.claimsMapping')}
            testId="idp-advanced-help"
          >
            <Typography component="p" variant="body2">
              {t('systemConfig.identityProviders.claimsMappingHint')}
            </Typography>
            <Typography component="p" variant="body2">
              {t('systemConfig.identityProviders.endpointsAutoDiscovered')}
            </Typography>
          </HelpPopover>
        </Box>
        <Collapse in={advancedOpen}>
          <Box mt={1} p={2} bgcolor="grey.50" borderRadius={1}>
            <TextField
              label={t('systemConfig.identityProviders.claimsMapping')}
              value={claimsMapping}
              onChange={(e) => setClaimsMapping(e.target.value)}
              disabled={disabled}
              multiline
              minRows={2}
              maxRows={6}
              size="small"
              fullWidth
              placeholder="email:email&#10;name:display_name"
              sx={{ mb: 2 }}
            />
            <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={1}>
              <TextField size="small" label={t('systemConfig.identityProviders.authorizationEndpoint')} disabled fullWidth />
              <TextField size="small" label={t('systemConfig.identityProviders.tokenEndpoint')} disabled fullWidth />
              <TextField size="small" label={t('systemConfig.identityProviders.jwksEndpoint')} disabled fullWidth />
              <TextField size="small" label={t('systemConfig.identityProviders.userInfoEndpoint')} disabled fullWidth />
            </Box>
          </Box>
        </Collapse>
      </Box>

      {/* Action buttons */}
      <Box mt={3} display="flex" gap={1}>
        <Button variant="contained" onClick={() => void handleSave()} disabled={disabled || saving}>
          {saving ? t('app.saving') : t('systemConfig.identityProviders.save')}
        </Button>
        <Button
          variant="outlined"
          onClick={() => setTestConfigOpen(true)}
          disabled={disabled || !issuerUrl}
        >
          {t('systemConfig.identityProviders.testConfig')}
        </Button>
        <Button
          variant="outlined"
          onClick={() => setTestLoginOpen(true)}
          disabled={disabled || !issuerUrl || !clientId}
        >
          {t('systemConfig.identityProviders.testLogin')}
        </Button>
      </Box>

      {/* Test modals */}
      <OIDCTestConfigModal
        open={testConfigOpen}
        onClose={() => setTestConfigOpen(false)}
        issuerUrl={issuerUrl}
        clientId={clientId}
      />
      <OIDCTestLoginModal
        open={testLoginOpen}
        onClose={() => setTestLoginOpen(false)}
        issuerUrl={issuerUrl}
        clientId={clientId}
        clientSecret={clientSecret || undefined}
      />
    </Box>
  )
}
