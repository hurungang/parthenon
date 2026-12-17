import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import { useCreateApiSession, useUpdateApiSession } from '../../hooks/useApiIntegrations'
import type {
  ApiKeyCredentialConfig,
  ApiSession,
  ApiSessionAuthType,
  ApiSessionCreatePayload,
  ApiSessionCredentials,
  ApiSessionUpdatePayload,
} from '../../types'

const AUTH_TYPES: ApiSessionAuthType[] = ['bearer_token', 'api_key', 'basic_auth', 'none']

type ApiKeyPreset = 'bearer' | 'x_api_key' | 'query' | 'advanced'
const API_KEY_PRESETS: ApiKeyPreset[] = ['bearer', 'x_api_key', 'query', 'advanced']

interface SessionFormState {
  name: string
  description: string
  auth_type: ApiSessionAuthType
  is_active: boolean
  is_default: boolean
  api_key_preset: ApiKeyPreset
  query_param_name: string
  header_name: string
  header_value_template: string
  api_key: string
  token: string
  username: string
  password: string
}

const EMPTY_FORM: SessionFormState = {
  name: '',
  description: '',
  // Bearer token is the most common REST API authentication method — default to it.
  auth_type: 'bearer_token',
  is_active: true,
  is_default: false,
  api_key_preset: 'bearer',
  query_param_name: 'api_key',
  header_name: 'Authorization',
  header_value_template: 'Bearer {api_key}',
  api_key: '',
  token: '',
  username: '',
  password: '',
}

function normalizeAuthType(value: string): ApiSessionAuthType {
  if (value === 'bearer_token' || value === 'basic_auth' || value === 'none') return value
  if (value === 'api_key') return 'api_key'
  return 'bearer_token'
}

interface ApiKeyConfigState {
  preset: ApiKeyPreset
  queryParamName: string
  headerName: string
  headerValueTemplate: string
}

const DEFAULT_API_KEY_CONFIG: ApiKeyConfigState = {
  preset: 'bearer',
  queryParamName: 'api_key',
  headerName: 'Authorization',
  headerValueTemplate: 'Bearer {api_key}',
}

function readApiKeyConfig(config?: ApiKeyCredentialConfig | null): ApiKeyConfigState {
  if (!config) return { ...DEFAULT_API_KEY_CONFIG }
  const location =
    config.carrier === 'query' || config.location === 'query' || config.in === 'query'
      ? 'query'
      : 'header'
  const name =
    location === 'query'
      ? config.query_param ?? config.param_name ?? config.name ?? 'api_key'
      : config.header_name ?? config.api_key_header ?? config.name ?? 'X-API-Key'
  if (typeof config.value_template === 'string' && config.value_template.trim()) {
    return {
      preset: 'advanced',
      queryParamName: 'api_key',
      headerName: String(name || 'Authorization'),
      headerValueTemplate: config.value_template,
    }
  }
  if (config.as_bearer) {
    return {
      preset: 'bearer',
      queryParamName: 'api_key',
      headerName: 'Authorization',
      headerValueTemplate: 'Bearer {api_key}',
    }
  }
  if (location === 'query') {
    return {
      preset: 'query',
      queryParamName: String(name || 'api_key'),
      headerName: 'Authorization',
      headerValueTemplate: 'Bearer {api_key}',
    }
  }
  if (String(name ?? '').toLowerCase() === 'x-api-key') {
    return {
      preset: 'x_api_key',
      queryParamName: 'api_key',
      headerName: 'X-API-Key',
      headerValueTemplate: '{api_key}',
    }
  }
  return {
    preset: 'advanced',
    queryParamName: 'api_key',
    headerName: String(name || 'X-API-Key'),
    headerValueTemplate: '{api_key}',
  }
}

export function sessionCredentialsConfigured(session: ApiSession): boolean {
  if (session.auth_type === 'none') return true
  return session.credentials_configured ?? session.is_configured ?? false
}

export interface ApiSessionFormDialogProps {
  open: boolean
  integrationId: string
  integrationName?: string
  integrationSlug?: string
  session: ApiSession | null
  existingSessions?: ApiSession[]
  onClose: () => void
  onSaved?: (session: ApiSession) => void
}

export function ApiSessionFormDialog({
  open,
  integrationId,
  integrationName,
  integrationSlug,
  session,
  existingSessions = [],
  onClose,
  onSaved,
}: ApiSessionFormDialogProps) {
  const { t } = useTranslation()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const createSession = useCreateApiSession()
  const updateSession = useUpdateApiSession()
  const [form, setForm] = useState<SessionFormState>(EMPTY_FORM)

  const isEdit = !!session
  const busy = createSession.isPending || updateSession.isPending
  const storedConfigured = session ? sessionCredentialsConfigured(session) : false
  const otherSessions = existingSessions.filter((s) => s.id !== session?.id)
  const onlySession = isEdit
    ? existingSessions.length <= 1
    : existingSessions.length === 0
  const configuredForCurrentType =
    !!session &&
    storedConfigured &&
    normalizeAuthType(session.auth_type) === form.auth_type

  useEffect(() => {
    if (!open) return
    clearDialogError()
    if (session) {
      const config = readApiKeyConfig(session.credential_config)
      setForm({
        name: session.name,
        description: session.description ?? '',
        auth_type: normalizeAuthType(session.auth_type),
        is_active: session.is_active,
        is_default: session.is_default || existingSessions.length <= 1,
        api_key_preset: config.preset,
        query_param_name: config.queryParamName,
        header_name: config.headerName,
        header_value_template: config.headerValueTemplate,
        api_key: '',
        token: '',
        username: '',
        password: '',
      })
    } else {
      setForm({
        ...EMPTY_FORM,
        is_default: existingSessions.length === 0,
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, session?.id])

  const close = () => {
    clearDialogError()
    onClose()
  }

  const patch = (updates: Partial<SessionFormState>) => {
    setForm((prev) => ({ ...prev, ...updates }))
  }

  const handleSave = async () => {
    try {
      clearDialogError()
      const name = form.name.trim()
      if (!name) {
        setDialogError(new Error(t('apiIntegrations.sessions.nameRequired')))
        return
      }
      if (
        otherSessions.some(
          (s) => s.name.trim().toLowerCase() === name.toLowerCase(),
        )
      ) {
        setDialogError(new Error(t('apiIntegrations.sessions.duplicateName', { name })))
        return
      }

      const credentials: ApiSessionCredentials = {}
      if (form.auth_type === 'api_key' && form.api_key.trim()) {
        credentials.api_key = form.api_key.trim()
      }
      if (form.auth_type === 'bearer_token' && form.token.trim()) {
        credentials.token = form.token.trim()
      }
      if (form.auth_type === 'basic_auth') {
        if (form.username.trim()) credentials.username = form.username.trim()
        if (form.password) credentials.password = form.password
      }

      if (form.auth_type !== 'none') {
        const basicHasAnyInput = !!form.username.trim() || !!form.password
        const missingSecret =
          form.auth_type === 'api_key'
            ? !configuredForCurrentType && !form.api_key.trim()
            : form.auth_type === 'bearer_token'
              ? !configuredForCurrentType && !form.token.trim()
              : configuredForCurrentType
                ? basicHasAnyInput && (!form.username.trim() || !form.password)
                : !form.username.trim() || !form.password
        if (missingSecret) {
          setDialogError(new Error(t('apiIntegrations.sessions.credentialsRequired')))
          return
        }
      }

      let credentialConfig: ApiKeyCredentialConfig | null = null
      if (form.auth_type === 'api_key') {
        switch (form.api_key_preset) {
          case 'bearer':
            credentialConfig = { in: 'header', name: 'Authorization', as_bearer: true }
            break
          case 'x_api_key':
            credentialConfig = { in: 'header', name: 'X-API-Key' }
            break
          case 'query':
            credentialConfig = {
              in: 'query',
              name: form.query_param_name.trim() || 'api_key',
            }
            break
          case 'advanced': {
            const headerName = form.header_name.trim() || 'X-API-Key'
            const headerValue = form.header_value_template.trim()
            if (!headerValue || !headerValue.includes('{api_key}')) {
              setDialogError(
                new Error(t('apiIntegrations.sessions.advancedHeaderValueRequiresKey')),
              )
              return
            }
            credentialConfig = {
              in: 'header',
              name: headerName,
              value_template: headerValue,
            }
            break
          }
        }
      }

      const hasCredentials = Object.keys(credentials).length > 0
      const basePayload = {
        name,
        description: form.description.trim() || null,
        auth_type: form.auth_type,
        is_active: form.is_active,
        is_default: onlySession ? true : form.is_default,
        credential_config: credentialConfig,
        ...(hasCredentials ? { credentials } : {}),
      }

      let saved: ApiSession
      if (session) {
        const payload: ApiSessionUpdatePayload = basePayload
        saved = await updateSession.mutateAsync({
          integrationId,
          sessionId: session.id,
          payload,
        })
      } else {
        const payload: ApiSessionCreatePayload = basePayload
        saved = await createSession.mutateAsync({ integrationId, payload })
      }
      clearDialogError()
      onSaved?.(saved)
      onClose()
    } catch (err) {
      setDialogError(err)
    }
  }

  const configuredChip =
    form.auth_type === 'none' ? (
      <Chip label={t('apiIntegrations.sessions.noAuth')} size="small" variant="outlined" />
    ) : configuredForCurrentType || form.api_key.length > 0 || form.token.length > 0 || form.username.length > 0 ? (
      <Chip label={t('apiIntegrations.sessions.configured')} color="success" size="small" />
    ) : (
      <Chip label={t('apiIntegrations.sessions.notConfigured')} color="warning" size="small" />
    )

  return (
    <Dialog open={open} onClose={close} maxWidth="sm" fullWidth>
      <DialogTitle>
        <Box display="flex" alignItems="center" gap={0.5}>
          <span>
            {isEdit
              ? t('apiIntegrations.sessions.editTitle')
              : t('apiIntegrations.sessions.addTitle')}
          </span>
          <HelpPopover
            ariaLabel={t('apiIntegrations.sessions.formHelp.open')}
            title={t('apiIntegrations.sessions.formHelp.title')}
            testId="api-session-form-help"
          >
            <p>{t('apiIntegrations.sessions.formNote')}</p>
            <p>{t('apiIntegrations.sessions.apiKeyHint')}</p>
            <p>{t('apiIntegrations.sessions.bearerHint')}</p>
            <p>{t('apiIntegrations.sessions.basicHint')}</p>
            <p>{t('apiIntegrations.sessions.noneInfo')}</p>
            <p>{t('apiIntegrations.sessions.defaultHint')}</p>
          </HelpPopover>
        </Box>
        {(integrationName || integrationSlug) && (
          <Typography variant="body2" color="text.secondary">
            {integrationName}
            {integrationSlug ? ` · ${integrationSlug}` : ''}
          </Typography>
        )}
      </DialogTitle>
      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <Stack spacing={2} sx={{ mt: 0.5 }}>
          <TextField
            label={t('apiIntegrations.sessions.nameLabel')}
            value={form.name}
            onChange={(e) => patch({ name: e.target.value })}
            placeholder={t('apiIntegrations.sessions.namePlaceholder')}
            required
            fullWidth
            size="small"
          />
          <TextField
            label={t('app.description')}
            value={form.description}
            onChange={(e) => patch({ description: e.target.value })}
            placeholder={t('apiIntegrations.sessions.descriptionPlaceholder')}
            fullWidth
            size="small"
          />
          <Box display="flex" alignItems="center" gap={1}>
            <FormControl size="small" sx={{ flex: 1 }}>
              <InputLabel>{t('apiIntegrations.sessions.authTypeLabel')}</InputLabel>
              <Select
                label={t('apiIntegrations.sessions.authTypeLabel')}
                value={form.auth_type}
                onChange={(e) =>
                  patch({ auth_type: normalizeAuthType(String(e.target.value)) })
                }
              >
                {AUTH_TYPES.map((authType) => (
                  <MenuItem key={authType} value={authType}>
                    {t(`apiIntegrations.sessions.authTypes.${authType}`)}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <HelpPopover
              ariaLabel={t('apiIntegrations.sessions.authHelpAria')}
              title={t('apiIntegrations.sessions.authHelpTitle')}
              testId="api-session-auth-help"
            >
              <p>{t('apiIntegrations.sessions.authHelpBearer')}</p>
              <p>{t('apiIntegrations.sessions.authHelpApiKey')}</p>
              <p>{t('apiIntegrations.sessions.authHelpBasic')}</p>
              <p>{t('apiIntegrations.sessions.authHelpNone')}</p>
            </HelpPopover>
            {configuredChip}
          </Box>

          {form.auth_type === 'api_key' && storedConfigured && configuredForCurrentType && (
            <Chip
              label={t('apiIntegrations.sessions.stored')}
              size="small"
              variant="outlined"
              sx={{ alignSelf: 'flex-start' }}
            />
          )}

          {form.auth_type === 'api_key' && (
            <>
              <Box display="flex" alignItems="center" gap={0.5}>
                <FormControl size="small" sx={{ flex: 1 }}>
                  <InputLabel>{t('apiIntegrations.sessions.apiKeyPresetLabel')}</InputLabel>
                  <Select
                    label={t('apiIntegrations.sessions.apiKeyPresetLabel')}
                    value={form.api_key_preset}
                    onChange={(e) =>
                      patch({ api_key_preset: e.target.value as ApiKeyPreset })
                    }
                  >
                    {API_KEY_PRESETS.map((preset) => (
                      <MenuItem key={preset} value={preset}>
                        {t(`apiIntegrations.sessions.apiKeyPresets.${preset}`)}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
                <HelpPopover
                  ariaLabel={t('apiIntegrations.sessions.apiKeyPresetHelp.open')}
                  title={t('apiIntegrations.sessions.apiKeyPresetHelp.title')}
                  testId="api-key-preset-help"
                >
                  <p>{t('apiIntegrations.sessions.apiKeyPresetHints.bearer')}</p>
                  <p>{t('apiIntegrations.sessions.apiKeyPresetHints.x_api_key')}</p>
                  <p>{t('apiIntegrations.sessions.apiKeyPresetHints.query')}</p>
                  <p>{t('apiIntegrations.sessions.apiKeyPresetHints.advanced')}</p>
                </HelpPopover>
              </Box>
              {form.api_key_preset === 'query' && (
                <TextField
                  label={t('apiIntegrations.sessions.queryParamName')}
                  value={form.query_param_name}
                  onChange={(e) => patch({ query_param_name: e.target.value })}
                  size="small"
                  fullWidth
                />
              )}
              {form.api_key_preset === 'advanced' && (
                <Box display="flex" gap={1} flexWrap="wrap">
                  <TextField
                    label={t('apiIntegrations.sessions.advancedHeaderName')}
                    value={form.header_name}
                    onChange={(e) => patch({ header_name: e.target.value })}
                    size="small"
                    sx={{ flex: 1, minWidth: 180 }}
                  />
                  <TextField
                    label={t('apiIntegrations.sessions.advancedHeaderValue')}
                    value={form.header_value_template}
                    onChange={(e) => patch({ header_value_template: e.target.value })}
                    size="small"
                    sx={{ flex: 1.5, minWidth: 220 }}
                    placeholder={t('apiIntegrations.sessions.advancedHeaderValuePlaceholder')}
                  />
                </Box>
              )}
              <TextField
                label={t('apiIntegrations.sessions.apiKeyLabel')}
                type="password"
                autoComplete="new-password"
                value={form.api_key}
                onChange={(e) => patch({ api_key: e.target.value })}
                placeholder={
                  storedConfigured && configuredForCurrentType
                    ? t('apiIntegrations.sessions.storedPlaceholder')
                    : t('apiIntegrations.sessions.apiKeyPlaceholder')
                }
                fullWidth
                size="small"
                required={!configuredForCurrentType}
              />
            </>
          )}

          {form.auth_type === 'bearer_token' && (
            <TextField
              label={t('apiIntegrations.sessions.bearerTokenLabel')}
              type="password"
              autoComplete="new-password"
              value={form.token}
              onChange={(e) => patch({ token: e.target.value })}
              placeholder={
                storedConfigured && configuredForCurrentType
                  ? t('apiIntegrations.sessions.storedPlaceholder')
                  : t('apiIntegrations.sessions.bearerPlaceholder')
              }
              fullWidth
              size="small"
              required={!configuredForCurrentType}
            />
          )}

          {form.auth_type === 'basic_auth' && (
            <>
              <TextField
                label={t('apiIntegrations.sessions.usernameLabel')}
                value={form.username}
                onChange={(e) => patch({ username: e.target.value })}
                placeholder={
                  storedConfigured && configuredForCurrentType
                    ? t('apiIntegrations.sessions.storedUsernamePlaceholder')
                    : t('apiIntegrations.sessions.usernamePlaceholder')
                }
                fullWidth
                size="small"
                autoComplete="off"
                required={!configuredForCurrentType}
              />
              <TextField
                label={t('apiIntegrations.sessions.passwordLabel')}
                type="password"
                autoComplete="new-password"
                value={form.password}
                onChange={(e) => patch({ password: e.target.value })}
                placeholder={
                  storedConfigured && configuredForCurrentType
                    ? t('apiIntegrations.sessions.storedPlaceholder')
                    : t('apiIntegrations.sessions.passwordPlaceholder')
                }
                fullWidth
                size="small"
                required={!configuredForCurrentType}
              />
            </>
          )}


          <Box display="flex" alignItems="center" gap={2} flexWrap="wrap">
            <FormControlLabel
              control={
                <Switch
                  checked={form.is_active}
                  onChange={(e) => patch({ is_active: e.target.checked })}
                />
              }
              label={t('apiIntegrations.sessions.activeLabel')}
            />
            <FormControlLabel
              control={
                <Switch
                  checked={onlySession ? true : form.is_default}
                  disabled={onlySession}
                  onChange={(e) => patch({ is_default: e.target.checked })}
                />
              }
              label={t('apiIntegrations.sessions.defaultSession')}
            />
          </Box>

        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={busy}>
          {t('app.cancel')}
        </Button>
        <Button variant="contained" onClick={() => void handleSave()} disabled={busy}>
          {isEdit ? t('apiIntegrations.sessions.saveSession') : t('apiIntegrations.sessions.addTitle')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default ApiSessionFormDialog
