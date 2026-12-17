import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  Radio,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import EditIcon from '@mui/icons-material/Edit'
import DeleteIcon from '@mui/icons-material/Delete'
import CloseIcon from '@mui/icons-material/Close'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  useApiIntegrationSessions,
  useDeleteApiSession,
  useUpdateApiSession,
} from '../../hooks/useApiIntegrations'
import type { ApiSession } from '../../types'
import { ApiSessionFormDialog, sessionCredentialsConfigured } from './ApiSessionFormDialog'

function SessionsHelp({ slug }: { slug?: string }) {
  const { t } = useTranslation()
  return (
    <HelpPopover
      ariaLabel={t('apiIntegrations.sessions.help.open')}
      title={t('apiIntegrations.sessions.help.title')}
      testId="api-sessions-help"
    >
      {slug && <p>{t('apiIntegrations.sessions.subtitle', { slug })}</p>}
      <p>{t('apiIntegrations.sessions.sharedNote')}</p>
      <p>{t('apiIntegrations.sessions.secretsNote')}</p>
      <p>{t('apiIntegrations.sessions.autoDefaultInfo')}</p>
      <p>{t('apiIntegrations.sessions.selectDefaultHint')}</p>
      <p>{t('apiIntegrations.sessions.emptyHelp')}</p>
    </HelpPopover>
  )
}

export interface ApiSessionsPanelProps {
  integrationId: string
  integrationName?: string
  integrationSlug?: string
  hideTitle?: boolean
  onChanged?: () => void
}

function sessionAuthLabel(t: (key: string, opts?: Record<string, unknown>) => string, session: ApiSession): string {
  const type = String(session.auth_type)
  return t(`apiIntegrations.sessions.authTypes.${type}`, { defaultValue: type })
}

export function ApiSessionsPanel({
  integrationId,
  integrationName,
  integrationSlug,
  hideTitle = false,
  onChanged,
}: ApiSessionsPanelProps) {
  const { t } = useTranslation()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const { data: sessions, isLoading, error } = useApiIntegrationSessions(integrationId)
  const updateSession = useUpdateApiSession()
  const deleteSession = useDeleteApiSession()
  const [formOpen, setFormOpen] = useState(false)
  const [editSession, setEditSession] = useState<ApiSession | null>(null)

  const list = sessions ?? []
  const soleSession = list.length === 1
  const busy = updateSession.isPending || deleteSession.isPending

  const openCreate = () => {
    clearDialogError()
    setEditSession(null)
    setFormOpen(true)
  }

  const openEdit = (session: ApiSession) => {
    clearDialogError()
    setEditSession(session)
    setFormOpen(true)
  }

  const handleSetDefault = async (session: ApiSession) => {
    if (session.is_default || soleSession) return
    try {
      clearDialogError()
      await updateSession.mutateAsync({
        integrationId,
        sessionId: session.id,
        payload: { is_default: true },
      })
      onChanged?.()
    } catch (err) {
      setDialogError(err)
    }
  }

  const handleToggleActive = async (session: ApiSession, isActive: boolean) => {
    try {
      clearDialogError()
      await updateSession.mutateAsync({
        integrationId,
        sessionId: session.id,
        payload: { is_active: isActive },
      })
      onChanged?.()
    } catch (err) {
      setDialogError(err)
    }
  }

  const handleDelete = async (session: ApiSession) => {
    if (session.is_default && list.length > 1) {
      setDialogError(new Error(t('apiIntegrations.sessions.defaultBlockedDelete')))
      return
    }
    try {
      clearDialogError()
      await deleteSession.mutateAsync({ integrationId, sessionId: session.id })
      onChanged?.()
    } catch (err) {
      setDialogError(err)
    }
  }

  return (
    <Box>
      <Box display="flex" justifyContent="space-between" alignItems="center" gap={2} mb={2}>
        {!hideTitle ? (
          <Box display="flex" alignItems="center" gap={0.5}>
            <Typography variant="h6">{t('apiIntegrations.sessions.title')}</Typography>
            <SessionsHelp slug={integrationSlug} />
          </Box>
        ) : (
          <span />
        )}
        <Button variant="contained" size="small" startIcon={<AddIcon />} onClick={openCreate}>
          {t('apiIntegrations.sessions.add')}
        </Button>
      </Box>

      {dialogError != null && (
        <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
      )}
      {error != null && <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />}

      {isLoading ? (
        <CircularProgress size={24} />
      ) : (
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ width: 40 }} />
                <TableCell>{t('apiIntegrations.sessions.columns.name')}</TableCell>
                <TableCell>{t('apiIntegrations.sessions.columns.auth')}</TableCell>
                <TableCell>{t('apiIntegrations.sessions.columns.credentials')}</TableCell>
                <TableCell>{t('apiIntegrations.sessions.columns.active')}</TableCell>
                <TableCell>{t('apiIntegrations.sessions.columns.actions')}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {list.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6}>
                    <Typography variant="body2" color="text.secondary">
                      {t('apiIntegrations.sessions.empty')}
                    </Typography>
                  </TableCell>
                </TableRow>
              )}
              {list.map((session) => {
                const isDefault = session.is_default || soleSession
                const configured = sessionCredentialsConfigured(session)
                const config = session.credential_config
                const carrier =
                  config?.carrier === 'query' ||
                  config?.location === 'query' ||
                  config?.in === 'query'
                    ? 'query'
                    : 'header'
                const paramName =
                  carrier === 'query'
                    ? config?.query_param ?? config?.param_name ?? config?.name
                    : config?.header_name ?? config?.api_key_header ?? config?.name
                return (
                  <TableRow key={session.id}>
                    <TableCell>
                      <Tooltip
                        title={
                          soleSession
                            ? t('apiIntegrations.sessions.defaultOnlyTooltip')
                            : t('apiIntegrations.sessions.setDefaultTooltip')
                        }
                      >
                        <span>
                          <Radio
                            size="small"
                            checked={isDefault}
                            disabled={soleSession || busy}
                            onChange={() => void handleSetDefault(session)}
                            slotProps={{
                              input: { 'aria-label': t('apiIntegrations.sessions.setDefaultTooltip') },
                            }}
                          />
                        </span>
                      </Tooltip>
                    </TableCell>
                    <TableCell>
                      <Box display="flex" alignItems="center" gap={1} flexWrap="wrap">
                        <Typography variant="body2" fontWeight={500}>
                          {session.name}
                        </Typography>
                        {isDefault && (
                          <Chip
                            label={t('apiIntegrations.sessions.defaultLabel')}
                            color="secondary"
                            size="small"
                            variant="outlined"
                          />
                        )}
                      </Box>
                      {session.description && (
                        <Typography variant="caption" color="text.secondary" display="block">
                          {session.description}
                        </Typography>
                      )}
                      {session.auth_type === 'api_key' && paramName && (
                        <Typography variant="caption" color="text.secondary" display="block">
                          {t(`apiIntegrations.sessions.carrier${carrier === 'query' ? 'Query' : 'Header'}`)}:{' '}
                          <code>{String(paramName)}</code>
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>
                      <Chip label={sessionAuthLabel(t, session)} size="small" variant="outlined" />
                    </TableCell>
                    <TableCell>
                      {session.auth_type === 'none' ? (
                        <Chip label={t('apiIntegrations.sessions.noAuth')} size="small" variant="outlined" />
                      ) : configured ? (
                        <Chip label={t('apiIntegrations.sessions.configured')} color="success" size="small" />
                      ) : (
                        <Chip label={t('apiIntegrations.sessions.notConfigured')} color="warning" size="small" />
                      )}
                    </TableCell>
                    <TableCell>
                      <Switch
                        size="small"
                        checked={session.is_active}
                        disabled={busy}
                        onChange={(e) => void handleToggleActive(session, e.target.checked)}
                        slotProps={{
                          input: {
                            'aria-label': session.is_active
                              ? t('apiIntegrations.sessions.activeLabel')
                              : t('apiIntegrations.sessions.inactiveLabel'),
                          },
                        }}
                      />
                    </TableCell>
                    <TableCell>
                      <Tooltip title={t('apiIntegrations.sessions.editTooltip')}>
                        <IconButton size="small" onClick={() => openEdit(session)}>
                          <EditIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip
                        title={
                          isDefault && list.length > 1
                            ? t('apiIntegrations.sessions.deleteDefaultTooltip')
                            : t('apiIntegrations.sessions.removeTooltip')
                        }
                      >
                        <span>
                          <IconButton
                            size="small"
                            color="error"
                            disabled={isDefault && list.length > 1}
                            onClick={() => void handleDelete(session)}
                          >
                            <DeleteIcon fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1.5 }}>
        {t('apiIntegrations.sessions.footerCount', { count: list.length })}
      </Typography>

      <ApiSessionFormDialog
        open={formOpen}
        integrationId={integrationId}
        integrationName={integrationName}
        integrationSlug={integrationSlug}
        session={editSession}
        existingSessions={list}
        onClose={() => {
          setFormOpen(false)
          clearDialogError()
        }}
        onSaved={() => onChanged?.()}
      />
    </Box>
  )
}

export interface ApiSessionsDialogProps {
  open: boolean
  integrationId: string | null
  integrationName?: string
  integrationSlug?: string
  onClose: () => void
}

export function ApiSessionsDialog({
  open,
  integrationId,
  integrationName,
  integrationSlug,
  onClose,
}: ApiSessionsDialogProps) {
  const { t } = useTranslation()
  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        <Box display="flex" justifyContent="space-between" alignItems="center">
          <Box display="flex" alignItems="center" gap={0.5}>
            <Typography variant="h6">
              {t('apiIntegrations.sessions.title')}
              {integrationName ? ` — ${integrationName}` : ''}
            </Typography>
            <SessionsHelp slug={integrationSlug} />
          </Box>
          <IconButton size="small" aria-label={t('app.close')} onClick={onClose}>
            <CloseIcon />
          </IconButton>
        </Box>
      </DialogTitle>
      <DialogContent dividers>
        {integrationId && (
          <ApiSessionsPanel
            integrationId={integrationId}
            integrationName={integrationName}
            integrationSlug={integrationSlug}
            hideTitle
          />
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t('app.close')}</Button>
      </DialogActions>
    </Dialog>
  )
}

export default ApiSessionsPanel
