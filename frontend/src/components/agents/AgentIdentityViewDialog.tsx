import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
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
  Typography,
} from '@mui/material'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import {
  listAgentTypesForIdentity,
  listIdentityRoles,
} from '../../api/agentIdentityApi'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import { identityKindOf, isBuiltInIdentity } from '../../utils/agentIdentityUtils'
import { invalidateIdentityAndUsage } from '../../utils/identityQueries'
import { AgentIdentityRetireDialog } from './AgentIdentityRetireDialog'
import { AgentIdentityDeleteDialog } from './AgentIdentityDeleteDialog'
import { AssignRolesToIdentityDialog } from '../../pages/agents/AssignRolesToIdentityDialog'
import type { AgentIdentity, AgentRole, AgentType } from '../../types'

function statusColor(status: string): 'success' | 'warning' | 'error' | 'default' {
  if (status === 'active') return 'success'
  if (status === 'suspended') return 'warning'
  if (status === 'deprovisioned') return 'error'
  return 'default'
}

interface AgentIdentityViewDialogProps {
  open: boolean
  identityId: string | null
  onClose: () => void
}

/**
 * Kind-aware detail dialog for a single AgentIdentity.
 *
 * - Built-in: evaluation banner, credentials card ("not applicable / never
 *   expires / no re-authentication"), assigned roles, linked agent types with
 *   the delete-blocked note, retire/delete actions.
 * - Provider-backed: the existing identity details, token-health card and
 *   re-authenticate action, unchanged.
 *
 * A token surface is never rendered for a built-in identity.
 */
export function AgentIdentityViewDialog({
  open,
  identityId,
  onClose,
}: AgentIdentityViewDialogProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [reauthing, setReauthing] = useState(false)
  const [retireOpen, setRetireOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [assignRolesOpen, setAssignRolesOpen] = useState(false)
  const [dialogError, setDialogError] = useState<unknown>(null)

  const {
    data: identity,
    isLoading,
    error,
  } = useQuery<AgentIdentity>({
    queryKey: ['agents', 'identities', identityId],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentIdentity>(`/agents/identities/${identityId}`)
      return data
    },
    enabled: open && !!identityId,
  })

  const builtIn = isBuiltInIdentity(identity)

  // Built-in-only extras: assigned roles and linked agent types. Provider
  // rows keep the existing dialog with no additional reads.
  const { data: assignedRoles } = useQuery<AgentRole[]>({
    queryKey: ['agents', 'identities', identityId, 'roles'],
    queryFn: () => listIdentityRoles(identityId!),
    enabled: open && !!identityId && builtIn,
    retry: false,
  })

  const { data: linkedAgentTypes } = useQuery<AgentType[]>({
    queryKey: ['agents', 'types', 'linked-to-identity', identityId],
    queryFn: () => listAgentTypesForIdentity(identityId!),
    enabled: open && !!identityId && builtIn,
    retry: false,
  })

  const handleEdit = () => {
    onClose()
    navigate('/agents/identities')
  }

  const handleClose = () => {
    onClose()
    setDialogError(null)
  }

  const handleReauth = async () => {
    if (!identity) return
    try {
      setReauthing(true)
      setDialogError(null)
      const { data } = await apiClient.get<{ authorization_url: string }>(
        `/agents/identities/${identity.id}/reauth-url`,
      )
      const popup = window.open(
        data.authorization_url,
        'agentReauth',
        'width=600,height=700,menubar=no,toolbar=no,location=yes,status=no',
      )
      const handleMessage = async (event: MessageEvent) => {
        if (event.origin !== window.location.origin) return
        if (
          event.data?.type === 'AGENT_OAUTH_SUCCESS' ||
          event.data?.type === 'MCP_OAUTH_SUCCESS'
        ) {
          window.removeEventListener('message', handleMessage)
          popup?.close()
          await invalidateIdentityAndUsage(queryClient)
          await queryClient.invalidateQueries({
            queryKey: ['agents', 'identities', identity.id],
          })
        }
      }
      window.addEventListener('message', handleMessage)
      const check = setInterval(() => {
        if (popup?.closed) {
          clearInterval(check)
          window.removeEventListener('message', handleMessage)
        }
      }, 500)
    } catch (err) {
      setDialogError(err)
    } finally {
      setReauthing(false)
    }
  }

  const detailRow = (label: string, value: ReactNode) => (
    <Grid size={{ xs: 12, sm: 6 }}>
      <Typography variant="caption" color="text.secondary" display="block">
        {label}
      </Typography>
      <Box mt={0.25}>{value}</Box>
    </Grid>
  )

  const formatExpiry = (value: string | null): string =>
    value ? new Date(value).toLocaleString() : t('agents.identities.noExpiryReported')

  return (
    <Dialog
      open={open}
      onClose={handleClose}
      maxWidth="xl"
      fullWidth
      PaperProps={{ sx: { width: { xs: '100%', sm: '90%', lg: '95%' } } }}
    >
      <DialogTitle>{t('agents.identities.viewTitle')}</DialogTitle>

      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        {error != null && (
          <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />
        )}
        {isLoading && (
          <Box display="flex" justifyContent="center" p={4}>
            <CircularProgress />
          </Box>
        )}

        {identity && (
          <Box>
            <Box display="flex" alignItems="center" gap={1} flexWrap="wrap" mb={2}>
              <Typography variant="h6" fontWeight={700}>
                {identity.name}
              </Typography>
              <Chip
                size="small"
                color={identityKindOf(identity) === 'built_in' ? 'secondary' : 'info'}
                label={t(
                  identityKindOf(identity) === 'built_in'
                    ? 'agents.identities.kindBuiltIn'
                    : 'agents.identities.kindProvider',
                )}
              />
              <Chip
                size="small"
                color={statusColor(identity.status)}
                label={t(
                  `agents.identities.status${identity.status.replace(/^./, (c: string) => c.toUpperCase())}`,
                )}
              />
            </Box>

            {builtIn ? (
              <Alert severity="info" icon={false} sx={{ mb: 2 }}>
                <Typography variant="body2" fontWeight={700} mb={0.5}>
                  {t('agents.identities.builtInBannerTitle')}
                </Typography>
                <Typography variant="body2">
                  {t('agents.identities.builtInBannerBody')}
                </Typography>
              </Alert>
            ) : (
              <Alert severity="info" icon={false} sx={{ mb: 2 }}>
                <Typography variant="body2" fontWeight={700} mb={0.5}>
                  {t('agents.identities.providerBannerTitle')}
                </Typography>
                <Typography variant="body2">
                  {t('agents.identities.providerBannerBody')}
                </Typography>
              </Alert>
            )}

            <Grid container spacing={1.5}>
              {detailRow(
                t('agents.identities.detailKind'),
                <Typography variant="body2">
                  {t(
                    builtIn
                      ? 'agents.identities.detailKindBuiltIn'
                      : 'agents.identities.detailKindProvider',
                  )}
                </Typography>,
              )}
              {detailRow(
                t('app.status'),
                <Box display="flex" alignItems="center" gap={1}>
                  <Chip
                    size="small"
                    color={statusColor(identity.status)}
                    label={t(
                      `agents.identities.status${identity.status.replace(/^./, (c: string) => c.toUpperCase())}`,
                    )}
                  />
                  <Typography variant="caption" color="text.secondary">
                    {builtIn
                      ? identity.status === 'deprovisioned'
                        ? t('agents.identities.detailRetiredNote')
                        : ''
                      : t('agents.identities.detailProviderManagedStatus')}
                  </Typography>
                </Box>,
              )}
              {detailRow(
                t('agents.identities.detailCreated'),
                <Typography variant="body2">
                  {new Date(identity.created_at).toLocaleString()}
                </Typography>,
              )}
              {!builtIn &&
                detailRow(
                  t('agents.identities.realmName'),
                  <Typography variant="body2">{identity.realm_name ?? '—'}</Typography>,
                )}
              {!builtIn &&
                detailRow(
                  t('agents.identities.realmUsername'),
                  <Typography variant="body2">{identity.realm_username ?? '—'}</Typography>,
                )}
            </Grid>

            <Divider sx={{ my: 2 }} />

            <Grid container spacing={2}>
              <Grid size={{ xs: 12, md: 6 }}>
                {builtIn ? (
                  /* Credentials card — explicitly not applicable for built-in */
                  <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 2 }}>
                    <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
                      <Typography variant="subtitle2" fontWeight={700}>
                        {t('agents.identities.credentialsTitle')}
                      </Typography>
                      <Chip
                        size="small"
                        color="success"
                        label={t('agents.identities.credentialsNotApplicable')}
                      />
                    </Box>
                    <Typography variant="body2">
                      <strong>{t('agents.identities.credentialsKey')}:</strong>{' '}
                      {t('agents.identities.credentialsNoneValue')}
                    </Typography>
                    <Typography variant="body2" mt={0.5}>
                      <strong>{t('agents.identities.credentialsExpiryKey')}:</strong>{' '}
                      {t('agents.identities.credentialsNeverExpires')}
                    </Typography>
                    <Typography variant="body2" mt={0.5}>
                      <strong>{t('agents.identities.credentialsReauthKey')}:</strong>{' '}
                      {t('agents.identities.credentialsReauthNotRequired')}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" display="block" mt={1}>
                      {t('agents.identities.credentialsMutedNote')}
                    </Typography>
                    <Alert severity="warning" sx={{ mt: 1.5 }}>
                      <Typography variant="body2" fontWeight={600}>
                        {t('agents.identities.credentialsPerIdentityTitle')}
                      </Typography>
                      <Typography variant="body2">
                        {t('agents.identities.credentialsPerIdentityBody')}
                      </Typography>
                    </Alert>
                  </Box>
                ) : (
                  /* Provider-backed token health card — unchanged concern */
                  <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 2 }}>
                    <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
                      <Typography variant="subtitle2" fontWeight={700}>
                        {t('agents.identities.tokenHealthCardTitle')}
                      </Typography>
                      <Chip
                        size="small"
                        color={identity.token_status === 'refresh_failed' ? 'error' : 'success'}
                        label={
                          identity.token_status === 'refresh_failed'
                            ? t('agents.identities.tokenExpired')
                            : t('agents.identities.tokenHealthValid')
                        }
                      />
                    </Box>
                    <Typography variant="body2">
                      <strong>{t('agents.identities.tokenHealthRefreshKey')}:</strong>{' '}
                      {identity.has_refresh_token
                        ? t('agents.identities.tokenHealthRefreshValid', {
                            date: formatExpiry(identity.refresh_token_expires_at),
                          })
                        : t('agents.identities.noToken')}
                    </Typography>
                    <Typography variant="body2" mt={0.5}>
                      <strong>{t('agents.identities.tokenHealthAccessKey')}:</strong>{' '}
                      {t('agents.identities.tokenHealthAccessRenews')} ·{' '}
                      {formatExpiry(identity.token_expires_at)}
                    </Typography>
                    <Typography variant="body2" mt={0.5}>
                      {`${t('agents.identities.tokenHealthRealmKey')}: ${identity.realm_name ?? '—'}`}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" display="block" mt={1}>
                      {t('agents.identities.tokenHealthMutedNote')}
                    </Typography>
                    <Button
                      size="small"
                      variant="outlined"
                      sx={{ mt: 1.5 }}
                      onClick={handleReauth}
                      disabled={reauthing}
                      startIcon={
                        reauthing ? <CircularProgress size={14} /> : undefined
                      }
                    >
                      {t('agents.identities.reauthenticateNow')}
                    </Button>
                  </Box>
                )}
              </Grid>

              <Grid size={{ xs: 12, md: 6 }}>
                <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 2 }}>
                  <Typography variant="subtitle2" fontWeight={700} mb={1}>
                    {t('agents.identities.rolesCardTitle')}
                  </Typography>
                  {builtIn ? (
                    <>
                      {(assignedRoles ?? []).length === 0 ? (
                        <Typography variant="body2" color="text.secondary">
                          {t('agents.roles.empty')}
                        </Typography>
                      ) : (
                        <Box display="flex" gap={0.5} flexWrap="wrap">
                          {(assignedRoles ?? []).map((role) => (
                            <Chip key={role.id} size="small" label={role.name} />
                          ))}
                        </Box>
                      )}
                      <Typography
                        variant="caption"
                        color="text.secondary"
                        display="block"
                        mt={1}
                      >
                        {t('agents.identities.rolesCardHintBuiltIn')}
                      </Typography>
                      <Button
                        size="small"
                        sx={{ mt: 1 }}
                        onClick={() => setAssignRolesOpen(true)}
                      >
                        {t('agents.identities.assignRoles')}
                      </Button>
                    </>
                  ) : (
                    <Typography variant="body2" color="text.secondary">
                      {t('agents.identities.rolesCardHintProvider')}
                    </Typography>
                  )}
                </Box>
              </Grid>

              {builtIn && (
                <Grid size={{ xs: 12 }}>
                  <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 2 }}>
                    <Typography variant="subtitle2" fontWeight={700} mb={1}>
                      {t('agents.identities.linkedCardTitle')}
                    </Typography>
                    {(linkedAgentTypes ?? []).length === 0 ? (
                      <Typography variant="body2" color="text.secondary">
                        {t('agents.identities.linkedEmpty')}
                      </Typography>
                    ) : (
                      (linkedAgentTypes ?? []).map((agentType) => (
                        <Box
                          key={agentType.id}
                          display="flex"
                          alignItems="center"
                          justifyContent="space-between"
                          gap={1}
                          py={0.75}
                          sx={{ borderBottom: 1, borderColor: 'divider' }}
                        >
                          <Box>
                            <Typography variant="body2" fontWeight={600}>
                              {agentType.name}
                            </Typography>
                            <Typography variant="caption" color="text.secondary">
                              {t('agents.identities.linkedItemSub')}
                            </Typography>
                          </Box>
                          <Button
                            size="small"
                            onClick={() => {
                              onClose()
                              navigate('/agents', {
                                state: { openDialogFor: agentType.id },
                              })
                            }}
                          >
                            {t('agents.identities.openAgentType')}
                          </Button>
                        </Box>
                      ))
                    )}
                    <Typography variant="caption" color="text.secondary" display="block" mt={1}>
                      {t('agents.identities.linkedDeleteNote')}
                    </Typography>
                  </Box>
                </Grid>
              )}

              <Grid size={{ xs: 12 }}>
                <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 2 }}>
                  <Typography variant="subtitle2" fontWeight={700} mb={1}>
                    {t('agents.identities.whereTitle')}
                  </Typography>
                  <Grid container spacing={1}>
                    {detailRow(
                      t('agents.identities.whereLogsKey'),
                      <Typography variant="body2">
                        {t('agents.identities.whereLogsValue')}
                      </Typography>,
                    )}
                    {detailRow(
                      t('agents.identities.whereAuditKey'),
                      <Typography variant="body2">
                        {t('agents.identities.whereAuditValue')}
                      </Typography>,
                    )}
                    {detailRow(
                      t('agents.identities.whereVisibilityKey'),
                      <Typography variant="body2">
                        {t('agents.identities.whereVisibilityValue')}
                      </Typography>,
                    )}
                  </Grid>
                </Box>
              </Grid>
            </Grid>
          </Box>
        )}
      </DialogContent>

      <DialogActions>
        {identity && builtIn && identity.status !== 'deprovisioned' && (
          <Button color="warning" onClick={() => setRetireOpen(true)}>
            {t('agents.identities.retire')}
          </Button>
        )}
        {identity && (
          <Button color="error" onClick={() => setDeleteOpen(true)}>
            {t('app.delete')}
          </Button>
        )}
        <Box flex={1} />
        <Button variant="outlined" onClick={handleEdit}>
          {t('app.edit')}
        </Button>
        <Button onClick={handleClose}>{t('app.close')}</Button>
      </DialogActions>

      {identity && (
        <AssignRolesToIdentityDialog
          open={assignRolesOpen}
          identity={identity}
          onClose={() => setAssignRolesOpen(false)}
          onSaved={async () => {
            setAssignRolesOpen(false)
            await queryClient.invalidateQueries({
              queryKey: ['agents', 'identities', identityId, 'roles'],
            })
          }}
        />
      )}

      <AgentIdentityRetireDialog
        open={retireOpen}
        identity={identity ?? null}
        onClose={() => setRetireOpen(false)}
        onSaved={async () => {
          await queryClient.invalidateQueries({
            queryKey: ['agents', 'identities', identityId],
          })
        }}
      />

      <AgentIdentityDeleteDialog
        open={deleteOpen}
        identity={identity ?? null}
        onClose={() => setDeleteOpen(false)}
        onSaved={async () => {
          onClose()
        }}
        onOpenAgentType={(agentTypeId) => {
          onClose()
          navigate('/agents', { state: { openDialogFor: agentTypeId } })
        }}
      />
    </Dialog>
  )
}
