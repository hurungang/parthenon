import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  LinearProgress,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import ArchiveIcon from '@mui/icons-material/Archive'
import AssignmentIcon from '@mui/icons-material/Assignment'
import DeleteIcon from '@mui/icons-material/Delete'
import KeyIcon from '@mui/icons-material/Key'
import RefreshIcon from '@mui/icons-material/Refresh'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import { getTenantUsage } from '../../api/tenantApi'
import { TENANT_USAGE_QUERY_KEY } from '../../api/agentIdentityApi'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { AgentIdentityDialog } from '../../components/agents/AgentIdentityDialog'
import { AgentIdentityDeleteDialog } from '../../components/agents/AgentIdentityDeleteDialog'
import { AgentIdentityRetireDialog } from '../../components/agents/AgentIdentityRetireDialog'
import { AssignRolesToIdentityDialog } from './AssignRolesToIdentityDialog'
import { ErrorSnackbar } from '../../components/common/ErrorSnackbar'
import type { AgentIdentity, TenantUsageRead } from '../../types'
import { identityKindOf, isBuiltInIdentity } from '../../utils/agentIdentityUtils'
import { usePagination } from '../../hooks/usePagination'

function statusColor(
  status: string,
): 'success' | 'warning' | 'error' | 'default' {
  if (status === 'active') return 'success'
  if (status === 'suspended') return 'warning'
  if (status === 'deprovisioned') return 'error'
  return 'default'
}

/** Token health window shared with the dashboard (7 days). */
const TOKEN_EXPIRING_WINDOW_MS = 7 * 24 * 60 * 60 * 1000

interface IdentityTokenStatus {
  label: string
  color: 'success' | 'warning' | 'error'
  tooltip: string
}

/**
 * Agent Identity list page.
 *
 * Shows both identity kinds with a kind column, a built-in quota strip driven
 * by the tenant-usage read, and kind-aware row actions: built-in rows offer
 * assign roles / retire / delete; provider-backed rows keep the unchanged
 * refresh-token / re-authenticate actions and token-status chip.
 */
export function AgentIdentityListPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const pag = usePagination()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [refreshingId, setRefreshingId] = useState<string | null>(null)
  const [reauthingId, setReauthingId] = useState<string | null>(null)
  const [assignRolesIdentity, setAssignRolesIdentity] = useState<AgentIdentity | null>(null)
  const [identityToDelete, setIdentityToDelete] = useState<AgentIdentity | null>(null)
  const [identityToRetire, setIdentityToRetire] = useState<AgentIdentity | null>(null)

  // Error snackbar state
  const [errorMessage, setErrorMessage] = useState('')

  const { data: identities, isLoading, error } = useQuery<AgentIdentity[]>({
    queryKey: ['agents', 'identities', { limit: pag.limit, offset: pag.offset }],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentIdentity[]>('/agents/identities', {
        params: { limit: pag.limit, offset: pag.offset },
      })
      return data
    },
  })

  // Built-in quota strip — the same tenant-usage read the create dialog uses.
  const { data: usage } = useQuery<TenantUsageRead>({
    queryKey: TENANT_USAGE_QUERY_KEY,
    queryFn: getTenantUsage,
    retry: false,
  })
  const builtInUsed =
    typeof usage?.builtin_agent_identities === 'number'
      ? usage.builtin_agent_identities
      : null
  const builtInLimit =
    typeof usage?.max_builtin_agent_identities === 'number'
      ? usage.max_builtin_agent_identities
      : null
  const hasQuota = builtInUsed !== null && builtInLimit !== null
  const quotaPercent =
    hasQuota && builtInLimit! > 0
      ? Math.min(100, Math.round((builtInUsed! / builtInLimit!) * 100))
      : 100
  const limitReached = hasQuota && builtInUsed! >= builtInLimit!
  const remaining = hasQuota ? Math.max(0, builtInLimit! - builtInUsed!) : 0
  const tierLabel = t(`tenant.quota.tier.${usage?.tier ?? 'free'}`)

  const invalidateIdentities = async () => {
    await queryClient.invalidateQueries({ queryKey: ['agents', 'identities'] })
    await queryClient.invalidateQueries({ queryKey: TENANT_USAGE_QUERY_KEY })
  }

  const handleOpenCreate = () => {
    setDialogOpen(true)
  }

  const handleRefreshToken = async (identity: AgentIdentity) => {
    setRefreshingId(identity.id)
    try {
      await apiClient.post(`/agents/identities/${identity.id}/refresh-token`)
      await invalidateIdentities()
    } catch (err: unknown) {
      // Display token refresh failure to user and refetch identity to update has_refresh_token status
      const errorDetail =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ??
        (err as Error)?.message ??
        t('app.error')
      setErrorMessage(
        t('agents.identities.refreshTokenError', { name: identity.name, error: errorDetail }),
      )
      // Refetch identities to update the has_refresh_token field (backend may have invalidated it)
      await invalidateIdentities()
    } finally {
      setRefreshingId(null)
    }
  }

  const handleReauth = async (identity: AgentIdentity) => {
    setReauthingId(identity.id)
    try {
      const { data } = await apiClient.get<{ authorization_url: string }>(
        `/agents/identities/${identity.id}/reauth-url`
      )
      // Open re-authentication in a popup so the user can complete the OAuth flow
      const popup = window.open(
        data.authorization_url,
        'agentReauth',
        'width=600,height=700,menubar=no,toolbar=no,location=yes,status=no'
      )
      const handleMessage = async (event: MessageEvent) => {
        if (event.origin !== window.location.origin) return
        if (event.data?.type === 'AGENT_OAUTH_SUCCESS' || event.data?.type === 'MCP_OAUTH_SUCCESS') {
          window.removeEventListener('message', handleMessage)
          popup?.close()
          await invalidateIdentities()
        }
      }
      window.addEventListener('message', handleMessage)
      // Cleanup listener if popup is closed without completing
      const check = setInterval(() => {
        if (popup?.closed) {
          clearInterval(check)
          window.removeEventListener('message', handleMessage)
        }
      }, 500)
    } catch {
      // Reauth URL fetch failed
    } finally {
      setReauthingId(null)
    }
  }

  const handleDialogClose = () => {
    setDialogOpen(false)
  }

  /**
   * Token status chip reflects the REFRESH token (authoritative when present).
   * An expired access token is not an error while the credential can still be
   * refreshed by Control Center. Without a refresh token the access-token
   * expiry is used as the fallback.
   *
   * Built-in identities carry no credentials at all — the caller renders a
   * "not applicable" caption instead of any token surface.
   */
  const getIdentityTokenStatus = (
    identity: AgentIdentity,
  ): IdentityTokenStatus | null => {
    const now = Date.now()
    const formatExpiry = (value: string) => new Date(value).toLocaleString()

    // Unrecoverable refresh failure — re-authentication required.
    if (identity.token_status === 'refresh_failed') {
      return {
        label: t('agents.identities.tokenExpired'),
        color: 'error',
        tooltip: t('agents.identities.reauthenticate'),
      }
    }

    if (identity.has_refresh_token) {
      if (!identity.refresh_token_expires_at) {
        return {
          label: t('agents.identities.tokenActive'),
          color: 'success',
          tooltip: t('agents.identities.refreshTokenNoExpiry'),
        }
      }
      const expiresAt = new Date(identity.refresh_token_expires_at).getTime()
      const tooltip = t('agents.identities.refreshTokenExpiresTooltip', {
        date: formatExpiry(identity.refresh_token_expires_at),
      })
      if (expiresAt <= now) {
        return { label: t('agents.identities.tokenExpired'), color: 'error', tooltip }
      }
      if (expiresAt - now <= TOKEN_EXPIRING_WINDOW_MS) {
        return { label: t('agents.identities.tokenExpiringSoon'), color: 'warning', tooltip }
      }
      return { label: t('agents.identities.tokenActive'), color: 'success', tooltip }
    }

    // No refresh token — fall back to the access-token expiry.
    if (!identity.token_expires_at) return null
    const accessExpiresAt = new Date(identity.token_expires_at).getTime()
    const tooltip = t('agents.identities.accessTokenExpiresTooltip', {
      date: formatExpiry(identity.token_expires_at),
    })
    if (accessExpiresAt <= now) {
      return { label: t('agents.identities.tokenExpired'), color: 'error', tooltip }
    }
    if (accessExpiresAt - now <= TOKEN_EXPIRING_WINDOW_MS) {
      return { label: t('agents.identities.tokenExpiringSoon'), color: 'warning', tooltip }
    }
    return { label: t('agents.identities.tokenActive'), color: 'success', tooltip }
  }

  return (
    <Box>
      <Box display="flex" justifyContent="space-between" alignItems="center" mb={3}>
        <Box>
          <Typography variant="h4" fontWeight={700}>{t('agents.identities.title')}</Typography>
          <Typography variant="body2" color="text.secondary" mt={0.5}>
            {t('agents.identities.subtitle')}
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<AddIcon />} onClick={handleOpenCreate}>
          {t('agents.identities.create')}
        </Button>
      </Box>

      {/* Built-in quota strip (used / limit / remaining) */}
      {hasQuota && (
        <Paper
          variant="outlined"
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 2,
            flexWrap: 'wrap',
            px: 2,
            py: 1.25,
            mb: 2,
          }}
        >
          <Box display="flex" alignItems="center" gap={2} flexWrap="wrap">
            <Typography
              variant="caption"
              fontWeight={700}
              textTransform="uppercase"
              color="text.secondary"
            >
              {t('agents.identities.quotaTitle')}
            </Typography>
            <Typography variant="body2" fontWeight={700}>
              {t('agents.identities.quotaCounter', {
                used: builtInUsed,
                limit: builtInLimit,
              })}
            </Typography>
            <Box display="flex" alignItems="center" gap={1} sx={{ minWidth: 200 }}>
              <Box sx={{ width: 120 }}>
                <LinearProgress
                  variant="determinate"
                  value={quotaPercent}
                  color={limitReached ? 'error' : 'primary'}
                  sx={{ height: 6, borderRadius: 999 }}
                />
              </Box>
              <Typography variant="caption" color="text.secondary">
                {limitReached
                  ? t('agents.identities.quotaLimitReached', { tier: tierLabel })
                  : t('agents.identities.quotaRemaining', {
                      tier: tierLabel,
                      count: remaining,
                    })}
              </Typography>
            </Box>
          </Box>
        </Paper>
      )}

      {isLoading && <CircularProgress />}
      {error && <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />}

      {!isLoading && !error && (
        <TableContainer component={Paper}>
          <Table>
            <TableHead>
              <TableRow>
                <TableCell>{t('app.name')}</TableCell>
                <TableCell>{t('agents.identities.kind')}</TableCell>
                <TableCell>{t('agents.identities.realmName')}</TableCell>
                <TableCell>{t('agents.identities.realmUsername')}</TableCell>
                <TableCell>{t('app.status')}</TableCell>
                <TableCell>
                  <Tooltip title={t('agents.identities.refreshTokenStatusTooltip')}>
                    <span>{t('agents.identities.refreshTokenStatus')}</span>
                  </Tooltip>
                </TableCell>
                <TableCell>{t('app.actions')}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {(identities ?? []).map((identity) => {
                const builtIn = isBuiltInIdentity(identity)
                const kind = identityKindOf(identity)
                const tokenStatus = builtIn ? null : getIdentityTokenStatus(identity)
                const isRefreshing = refreshingId === identity.id
                const isReathing = reauthingId === identity.id
                return (
                  <TableRow key={identity.id} hover>
                    <TableCell>
                      <Typography fontWeight={500}>{identity.name}</Typography>
                      <Typography variant="caption" color="text.secondary">
                        {builtIn
                          ? t('agents.identities.subtitleBuiltIn')
                          : identity.realm_name
                            ? t('agents.identities.subtitleProvider')
                            : ''}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        color={kind === 'built_in' ? 'secondary' : 'info'}
                        label={t(
                          kind === 'built_in'
                            ? 'agents.identities.kindBuiltIn'
                            : 'agents.identities.kindProvider',
                        )}
                      />
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2" color="text.secondary">
                        {identity.realm_name ?? '—'}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2" color="text.secondary">
                        {identity.realm_username ?? '—'}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Chip
                        label={t(`agents.identities.status${identity.status.replace(/^./, (c: string) => c.toUpperCase())}`)}
                        size="small"
                        color={statusColor(identity.status)}
                      />
                    </TableCell>
                    <TableCell>
                      {builtIn ? (
                        <Typography variant="caption" color="text.secondary">
                          {t('agents.identities.tokenNotApplicable')}
                        </Typography>
                      ) : tokenStatus ? (
                        <Tooltip title={tokenStatus.tooltip}>
                          <Chip
                            size="small"
                            color={tokenStatus.color}
                            label={tokenStatus.label}
                          />
                        </Tooltip>
                      ) : (
                        <Typography variant="caption" color="text.secondary">
                          {t('agents.identities.noToken')}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>
                      <Box display="flex" gap={0.5}>
                        <Tooltip title={t('agents.identities.assignRoles')}>
                          <IconButton
                            size="small"
                            onClick={() => setAssignRolesIdentity(identity)}
                          >
                            <AssignmentIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>

                        {builtIn && identity.status !== 'deprovisioned' && (
                          <Tooltip title={t('agents.identities.retire')}>
                            <IconButton
                              size="small"
                              color="warning"
                              onClick={() => setIdentityToRetire(identity)}
                            >
                              <ArchiveIcon fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        )}

                        {/* Provider-backed: unchanged refresh / re-auth actions */}
                        {!builtIn && (identity.has_refresh_token ? (
                          <Tooltip title={t('agents.identities.refreshToken')}>
                            <span>
                              <IconButton
                                size="small"
                                color="success"
                                onClick={() => handleRefreshToken(identity)}
                                disabled={isRefreshing}
                              >
                                {isRefreshing ? (
                                  <CircularProgress size={16} />
                                ) : (
                                  <RefreshIcon fontSize="small" />
                                )}
                              </IconButton>
                            </span>
                          </Tooltip>
                        ) : (
                          <Tooltip title={t('agents.identities.reauthenticate')}>
                            <span>
                              <IconButton
                                size="small"
                                color="error"
                                onClick={() => handleReauth(identity)}
                                disabled={isReathing}
                              >
                                {isReathing ? (
                                  <CircularProgress size={16} />
                                ) : (
                                  <KeyIcon fontSize="small" />
                                )}
                              </IconButton>
                            </span>
                          </Tooltip>
                        ))}

                        <Tooltip title={t('app.delete')}>
                          <IconButton
                            size="small"
                            color="error"
                            onClick={() => setIdentityToDelete(identity)}
                          >
                            <DeleteIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </Box>
                    </TableCell>
                  </TableRow>
                )
              })}
              {(identities ?? []).length === 0 && (
                <TableRow>
                  <TableCell colSpan={7} align="center">
                    <Typography color="text.secondary" py={3}>
                      {t('agents.identities.empty')}
                    </Typography>
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Typography variant="caption" color="text.secondary" display="block" mt={2}>
        {t('agents.identities.listFootnote')}
      </Typography>

      <TablePagination
        component="div"
        count={-1}
        page={pag.page}
        onPageChange={pag.onPageChange}
        rowsPerPage={pag.rowsPerPage}
        onRowsPerPageChange={pag.onRowsPerPageChange}
        rowsPerPageOptions={pag.rowsPerPageOptions}
        labelRowsPerPage={t('app.rowsPerPage')}
      />

      <AgentIdentityDialog
        open={dialogOpen}
        onClose={handleDialogClose}
        onSaved={async () => {
          await invalidateIdentities()
        }}
      />

      {assignRolesIdentity && (
        <AssignRolesToIdentityDialog
          open={!!assignRolesIdentity}
          identity={assignRolesIdentity}
          onClose={() => setAssignRolesIdentity(null)}
          onSaved={async () => {
            setAssignRolesIdentity(null)
            await invalidateIdentities()
          }}
        />
      )}

      <AgentIdentityRetireDialog
        open={!!identityToRetire}
        identity={identityToRetire}
        onClose={() => setIdentityToRetire(null)}
        onSaved={invalidateIdentities}
      />

      <AgentIdentityDeleteDialog
        open={!!identityToDelete}
        identity={identityToDelete}
        onClose={() => setIdentityToDelete(null)}
        onSaved={invalidateIdentities}
        onOpenAgentType={(agentTypeId) => {
          navigate('/agents', { state: { openDialogFor: agentTypeId } })
        }}
      />

      <ErrorSnackbar
        open={!!errorMessage}
        message={errorMessage}
        severity="error"
        onClose={() => setErrorMessage('')}
      />
    </Box>
  )
}
