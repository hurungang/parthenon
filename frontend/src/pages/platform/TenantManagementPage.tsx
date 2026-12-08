/**
 * TenantManagementPage — platform admin tenant console.
 *
 * Lists tenants with status/lifecycle/admin contact + license tier and
 * usage columns (users, agents, built-in identities, monthly runs), create
 * + edit dialogs (a create-time tier seeds the license from plan defaults),
 * license assignment dialog (tier select pre-filling editable limit fields
 * from the live plan defaults; assign / change / remove with explicit
 * free-fallback confirmation), a plan-defaults editor for the three tiers,
 * and suspend/resume/delete actions with confirmation.  Delete requires
 * typing the tenant address (slug).  All errors surface per the Dialog
 * Error Handling Standard (dialogError + PermissionDeniedAlert).
 */
import { useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  IconButton,
  MenuItem,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import EditIcon from '@mui/icons-material/Edit'
import DeleteIcon from '@mui/icons-material/Delete'
import PauseCircleIcon from '@mui/icons-material/PauseCircle'
import PlayCircleIcon from '@mui/icons-material/PlayCircle'
import RefreshIcon from '@mui/icons-material/Refresh'
import SettingsIcon from '@mui/icons-material/Settings'
import WorkspacePremiumIcon from '@mui/icons-material/WorkspacePremium'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  assignTenantLicense,
  createTenant,
  deleteTenant,
  getLicenseTierDefaults,
  listTenants,
  removeTenantLicense,
  resumeTenant,
  suspendTenant,
  updateLicenseTierDefault,
  updateTenant,
  type LicenseTierDefaultWrite,
  type Tenant,
  type TenantStatus,
} from '../../api/platformAdminApi'
import type { LicenseTier } from '../../types'

const STATUS_COLOR: Record<TenantStatus, 'success' | 'warning' | 'default'> = {
  active: 'success',
  suspended: 'warning',
  deleted: 'default',
}

/** Stable tier ordering for selects and the plan-defaults editor. */
const TIER_ORDER: LicenseTier[] = ['free', 'team', 'enterprise']

/** One tier's editable limit set. */
interface TierLimits {
  max_users: number
  max_agent_types: number
  monthly_agent_executions: number
  max_builtin_agent_identities: number
}

/**
 * Safe fallback used while the plan-defaults query loads (or if it is
 * unavailable) so the dialogs stay usable.
 */
const FALLBACK_TIER_DEFAULTS: Record<LicenseTier, TierLimits> = {
  free: {
    max_users: 10,
    max_agent_types: 5,
    monthly_agent_executions: 100,
    max_builtin_agent_identities: 5,
  },
  team: {
    max_users: 50,
    max_agent_types: 50,
    monthly_agent_executions: 5000,
    max_builtin_agent_identities: 25,
  },
  enterprise: {
    max_users: 500,
    max_agent_types: 500,
    monthly_agent_executions: 50000,
    max_builtin_agent_identities: 100,
  },
}

const TIER_COLOR: Record<LicenseTier, 'default' | 'primary' | 'secondary'> = {
  free: 'default',
  team: 'primary',
  enterprise: 'secondary',
}

const cloneTierDefaults = (
  source: Record<LicenseTier, TierLimits>,
): Record<LicenseTier, TierLimits> => ({
  free: { ...source.free },
  team: { ...source.team },
  enterprise: { ...source.enterprise },
})

interface TenantDialogState {
  open: boolean
  mode: 'create' | 'edit'
  tenant: Tenant | null
}

export function TenantManagementPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<TenantDialogState>({ open: false, mode: 'create', tenant: null })
  const [deleteTarget, setDeleteTarget] = useState<Tenant | null>(null)
  const [confirmSlug, setConfirmSlug] = useState('')
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const [pageError, setPageError] = useState<unknown>(null)

  const tenantsQuery = useQuery({
    queryKey: ['platform', 'tenants'],
    queryFn: () => listTenants(),
  })

  // Live plan defaults per tier — the single source for every preset.
  const tierDefaultsQuery = useQuery({
    queryKey: ['platform', 'license-tier-defaults'],
    queryFn: getLicenseTierDefaults,
  })

  const tierDefaults = useMemo<Record<LicenseTier, TierLimits>>(() => {
    const map = cloneTierDefaults(FALLBACK_TIER_DEFAULTS)
    for (const item of tierDefaultsQuery.data?.items ?? []) {
      map[item.tier] = {
        max_users: item.max_users,
        max_agent_types: item.max_agent_types,
        monthly_agent_executions: item.monthly_agent_executions,
        max_builtin_agent_identities: item.max_builtin_agent_identities,
      }
    }
    return map
  }, [tierDefaultsQuery.data])

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['platform', 'tenants'] })
  }

  const refresh = () => {
    clearDialogError()
    void tenantsQuery.refetch()
    void tierDefaultsQuery.refetch()
  }

  // ── Mutations ────────────────────────────────────────────────────────────
  const createMutation = useMutation({
    mutationFn: createTenant,
    onSuccess: () => {
      setDialog({ open: false, mode: 'create', tenant: null })
      invalidate()
    },
    onError: (err) => setDialogError(err),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Parameters<typeof updateTenant>[1] }) =>
      updateTenant(id, body),
    onSuccess: () => {
      setDialog({ open: false, mode: 'create', tenant: null })
      invalidate()
    },
    onError: (err) => setDialogError(err),
  })

  const suspendMutation = useMutation({
    mutationFn: suspendTenant,
    onSuccess: invalidate,
    onError: (err) => setPageError(err),
  })

  const resumeMutation = useMutation({
    mutationFn: resumeTenant,
    onSuccess: invalidate,
    onError: (err) => setPageError(err),
  })

  const deleteMutation = useMutation({
    mutationFn: ({ id, slug }: { id: string; slug: string }) => deleteTenant(id, slug),
    onSuccess: () => {
      setDeleteTarget(null)
      setConfirmSlug('')
      invalidate()
    },
    onError: (err) => setDialogError(err),
  })

  // ── License dialog state (Phase 10) ──────────────────────────────────────
  const [licenseTarget, setLicenseTarget] = useState<Tenant | null>(null)
  const [licenseTier, setLicenseTier] = useState<LicenseTier>('free')
  const [licenseUsers, setLicenseUsers] = useState<number>(
    FALLBACK_TIER_DEFAULTS.free.max_users,
  )
  const [licenseAgentTypes, setLicenseAgentTypes] = useState<number>(
    FALLBACK_TIER_DEFAULTS.free.max_agent_types,
  )
  const [licenseExecutions, setLicenseExecutions] = useState<number>(
    FALLBACK_TIER_DEFAULTS.free.monthly_agent_executions,
  )
  const [licenseBuiltin, setLicenseBuiltin] = useState<number>(
    FALLBACK_TIER_DEFAULTS.free.max_builtin_agent_identities,
  )
  const [removingLicense, setRemovingLicense] = useState(false)

  const licenseMutation = useMutation({
    mutationFn: () =>
      assignTenantLicense(licenseTarget!.id, {
        tier: licenseTier,
        max_users: licenseUsers,
        max_agent_types: licenseAgentTypes,
        monthly_agent_executions: licenseExecutions,
        max_builtin_agent_identities: licenseBuiltin,
      }),
    onSuccess: () => {
      setLicenseTarget(null)
      invalidate()
    },
    onError: (err) => setDialogError(err),
  })

  const removeLicenseMutation = useMutation({
    mutationFn: () => removeTenantLicense(licenseTarget!.id),
    onSuccess: () => {
      setLicenseTarget(null)
      setRemovingLicense(false)
      invalidate()
    },
    onError: (err) => setDialogError(err),
  })

  const openLicenseDialog = (tenant: Tenant) => {
    clearDialogError()
    setRemovingLicense(false)
    setLicenseTarget(tenant)
    const tier: LicenseTier = tenant.license?.tier ?? 'free'
    const defaults = tierDefaults[tier]
    setLicenseTier(tier)
    setLicenseUsers(tenant.license?.max_users ?? defaults.max_users)
    setLicenseAgentTypes(tenant.license?.max_agent_types ?? defaults.max_agent_types)
    setLicenseExecutions(
      tenant.license?.monthly_agent_executions ?? defaults.monthly_agent_executions,
    )
    setLicenseBuiltin(
      tenant.license?.max_builtin_agent_identities ?? defaults.max_builtin_agent_identities,
    )
  }

  const handleTierChange = (tier: LicenseTier) => {
    setLicenseTier(tier)
    // Pre-fill limit fields from the tier's plan defaults (still editable)
    const defaults = tierDefaults[tier]
    setLicenseUsers(defaults.max_users)
    setLicenseAgentTypes(defaults.max_agent_types)
    setLicenseExecutions(defaults.monthly_agent_executions)
    setLicenseBuiltin(defaults.max_builtin_agent_identities)
  }

  const licenseInputsValid =
    licenseUsers >= 1 && licenseAgentTypes >= 1 && licenseExecutions >= 1 && licenseBuiltin >= 0

  // ── Plan defaults dialog (Phase 10.19) ───────────────────────────────────
  const [defaultsOpen, setDefaultsOpen] = useState(false)

  const updateDefaultsMutation = useMutation({
    mutationFn: async (changes: { tier: LicenseTier; body: LicenseTierDefaultWrite }[]) => {
      for (const change of changes) {
        await updateLicenseTierDefault(change.tier, change.body)
      }
    },
    onSuccess: () => {
      setDefaultsOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['platform', 'license-tier-defaults'] })
      invalidate()
    },
    onError: (err) => setDialogError(err),
  })

  const tenants: Tenant[] = tenantsQuery.data?.items ?? []

  return (
    <Box p={3}>
      <Box
        display="flex"
        justifyContent="space-between"
        alignItems="center"
        mb={2}
        gap={2}
        flexWrap="wrap"
      >
        <Typography variant="h5" sx={{ whiteSpace: 'nowrap' }}>
          {t('platform.tenants.title')}
        </Typography>
        <Stack
          direction="row"
          spacing={1}
          alignItems="center"
          justifyContent="flex-end"
          flexWrap="wrap"
          useFlexGap
        >
          <Button
            startIcon={<SettingsIcon />}
            onClick={() => {
              clearDialogError()
              setDefaultsOpen(true)
            }}
            data-testid="plan-defaults-button"
            sx={{ whiteSpace: 'nowrap' }}
          >
            {t('platform.tenants.planDefaultsAction')}
          </Button>
          <Tooltip title={t('app.refresh')}>
            <IconButton onClick={refresh} aria-label="refresh">
              <RefreshIcon />
            </IconButton>
          </Tooltip>
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => {
              clearDialogError()
              setDialog({ open: true, mode: 'create', tenant: null })
            }}
            sx={{ whiteSpace: 'nowrap', flexShrink: 0 }}
          >
            {t('platform.tenants.create')}
          </Button>
        </Stack>
      </Box>

      {pageError != null && <PermissionDeniedAlert error={pageError} fallbackMessage={t('app.error')} />}

      <TableContainer component={Paper} sx={{ overflowX: 'auto' }}>
        <Table
          size="small"
          sx={{
            width: '100%',
            tableLayout: 'fixed',
            '& td, & th': { verticalAlign: 'middle', px: 1.5 },
          }}
        >
          <TableHead>
            <TableRow>
              <TableCell sx={{ width: '24%' }}>{t('platform.tenants.name')}</TableCell>
              <TableCell sx={{ width: '9%' }}>{t('platform.tenants.statusLabel')}</TableCell>
              <TableCell sx={{ width: '9%' }}>{t('platform.tenants.tier')}</TableCell>
              <TableCell sx={{ width: '32%' }}>{t('platform.tenants.usage')}</TableCell>
              <TableCell sx={{ width: '14%' }}>
                {t('platform.tenants.adminContact')}
              </TableCell>
              <TableCell sx={{ width: 120 }} align="right">
                {t('platform.tenants.actions')}
              </TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {tenantsQuery.isLoading ? (
              <TableRow>
                <TableCell colSpan={6} align="center">
                  <CircularProgress size={24} />
                </TableCell>
              </TableRow>
            ) : (
              tenants.map((tenant) => (
                <TableRow key={tenant.id} data-testid={`tenant-row-${tenant.slug}`}>
                  <TableCell>
                    <Box display="flex" alignItems="center" gap={1} minWidth={0}>
                      <Tooltip title={tenant.name}>
                        <Typography variant="body2" noWrap sx={{ minWidth: 0 }}>
                          {tenant.name}
                        </Typography>
                      </Tooltip>
                      {tenant.is_system_tenant && (
                        <Chip
                          size="small"
                          label={t('platform.tenants.system')}
                          sx={{ flexShrink: 0 }}
                        />
                      )}
                    </Box>
                    <Typography
                      variant="caption"
                      color="text.secondary"
                      noWrap
                      display="block"
                      title={`${tenant.slug}${
                        tenant.created_at
                          ? ` · ${new Date(tenant.created_at).toLocaleDateString()}`
                          : ''
                      }`}
                    >
                      {tenant.slug}
                      {tenant.created_at
                        ? ` · ${new Date(tenant.created_at).toLocaleDateString()}`
                        : ''}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Chip
                      size="small"
                      color={STATUS_COLOR[tenant.status]}
                      label={t(`platform.tenants.status.${tenant.status}`)}
                    />
                  </TableCell>
                  <TableCell data-testid={`tenant-tier-${tenant.slug}`}>
                    <Chip
                      size="small"
                      color={TIER_COLOR[tenant.usage?.tier ?? 'free']}
                      label={t(`platform.tenants.tierValue.${tenant.usage?.tier ?? 'free'}`)}
                    />
                  </TableCell>
                  <TableCell data-testid={`tenant-usage-${tenant.slug}`}>
                    {tenant.usage ? (
                      <Box
                        sx={{
                          display: 'flex',
                          flexWrap: 'wrap',
                          columnGap: 1.5,
                          rowGap: 0.25,
                        }}
                      >
                        {[
                          {
                            key: 'usageUsersShort',
                            used: tenant.usage.users,
                            max: tenant.usage.max_users,
                          },
                          {
                            key: 'usageAgentsShort',
                            used: tenant.usage.agent_types,
                            max: tenant.usage.max_agent_types,
                          },
                          {
                            key: 'usageBuiltinShort',
                            used: tenant.usage.builtin_agent_identities,
                            max: tenant.usage.max_builtin_agent_identities,
                          },
                          {
                            key: 'usageRunsShort',
                            used: tenant.usage.executions_this_month,
                            max: tenant.usage.monthly_agent_executions,
                          },
                        ].map((stat) => (
                          <Typography
                            key={stat.key}
                            variant="caption"
                            color="text.secondary"
                            sx={{ whiteSpace: 'nowrap' }}
                          >
                            {t(`platform.tenants.${stat.key}`, {
                              used: stat.used,
                              max: stat.max,
                            })}
                          </Typography>
                        ))}
                      </Box>
                    ) : (
                      '—'
                    )}
                  </TableCell>
                  <TableCell>
                    <Box minWidth={0}>
                      <Tooltip title={tenant.admin_contact_name ?? ''}>
                        <Typography variant="body2" noWrap>
                          {tenant.admin_contact_name || '—'}
                        </Typography>
                      </Tooltip>
                      {tenant.admin_contact_email && (
                        <Tooltip title={tenant.admin_contact_email}>
                          <Typography
                            variant="caption"
                            color="text.secondary"
                            noWrap
                            display="block"
                          >
                            {tenant.admin_contact_email}
                          </Typography>
                        </Tooltip>
                      )}
                    </Box>
                  </TableCell>
                  <TableCell
                    align="right"
                    sx={{
                      whiteSpace: 'nowrap',
                      px: 1,
                      '& .MuiIconButton-root': { p: 0.25 },
                    }}
                  >
                    <Box
                      display="flex"
                      justifyContent="flex-end"
                      alignItems="center"
                      gap={0}
                      flexWrap="nowrap"
                    >
                      <Tooltip title={t('platform.tenants.license')}>
                      <IconButton
                        size="small"
                        aria-label={`license-${tenant.slug}`}
                        data-testid={`license-button-${tenant.slug}`}
                        onClick={() => openLicenseDialog(tenant)}
                      >
                        <WorkspacePremiumIcon />
                      </IconButton>
                    </Tooltip>
                    {tenant.status === 'active' && !tenant.is_system_tenant && (
                      <Tooltip title={t('platform.tenants.suspend')}>
                        <IconButton
                          size="small"
                          aria-label={`suspend-${tenant.slug}`}
                          onClick={() =>
                            suspendMutation.mutate(tenant.id, { onError: (err) => setPageError(err) })
                          }
                        >
                          <PauseCircleIcon />
                        </IconButton>
                      </Tooltip>
                    )}
                    {tenant.status === 'suspended' && (
                      <Tooltip title={t('platform.tenants.resume')}>
                        <IconButton
                          size="small"
                          aria-label={`resume-${tenant.slug}`}
                          onClick={() => resumeMutation.mutate(tenant.id)}
                        >
                          <PlayCircleIcon />
                        </IconButton>
                      </Tooltip>
                    )}
                    <Tooltip title={t('platform.tenants.edit')}>
                      <IconButton
                        size="small"
                        aria-label={`edit-${tenant.slug}`}
                        onClick={() => {
                          clearDialogError()
                          setDialog({ open: true, mode: 'edit', tenant })
                        }}
                      >
                        <EditIcon />
                      </IconButton>
                    </Tooltip>
                      {!tenant.is_system_tenant && (
                        <Tooltip title={t('platform.tenants.delete')}>
                          <IconButton
                            size="small"
                            aria-label={`delete-${tenant.slug}`}
                            onClick={() => {
                              clearDialogError()
                              setConfirmSlug('')
                              setDeleteTarget(tenant)
                            }}
                          >
                            <DeleteIcon />
                          </IconButton>
                        </Tooltip>
                      )}
                    </Box>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>

      {/* Create / Edit dialog */}
      <TenantFormDialog
        dialog={dialog}
        creating={createMutation.isPending}
        saving={updateMutation.isPending}
        dialogError={dialogError}
        clearDialogError={clearDialogError}
        onClose={() => setDialog({ open: false, mode: 'create', tenant: null })}
        onSubmit={(values) => {
          if (dialog.mode === 'create') {
            createMutation.mutate(values.create!)
          } else if (dialog.tenant) {
            updateMutation.mutate({ id: dialog.tenant.id, body: values.update! })
          }
        }}
      />

      {/* Delete confirmation dialog — confirm by typing the tenant address */}
      <Dialog
        open={deleteTarget !== null}
        onClose={() => {
          setDeleteTarget(null)
          setConfirmSlug('')
          clearDialogError()
        }}
      >
        <DialogTitle>{t('platform.tenants.deleteTitle')}</DialogTitle>
        <DialogContent>
          {dialogError != null && (
            <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
          )}
          <DialogContentText mb={2}>
            {t('platform.tenants.deleteWarning', { name: deleteTarget?.name ?? '' })}
          </DialogContentText>
          <DialogContentText mb={1}>
            {t('platform.tenants.deleteConfirmPrompt', { slug: deleteTarget?.slug ?? '' })}
          </DialogContentText>
          <TextField
            size="small"
            fullWidth
            value={confirmSlug}
            onChange={(e) => setConfirmSlug(e.target.value)}
            data-testid="delete-confirm-input"
          />
        </DialogContent>
        <DialogActions>
          <Button
            onClick={() => {
              setDeleteTarget(null)
              setConfirmSlug('')
              clearDialogError()
            }}
          >
            {t('app.cancel')}
          </Button>
          <Button
            color="error"
            disabled={confirmSlug !== deleteTarget?.slug || deleteMutation.isPending}
            onClick={() => {
              clearDialogError()
              if (deleteTarget) {
                deleteMutation.mutate({ id: deleteTarget.id, slug: deleteTarget.slug })
              }
            }}
          >
            {t('platform.tenants.delete')}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Plan defaults dialog — the three tiers' editable limits */}
      <PlanDefaultsDialog
        open={defaultsOpen}
        defaults={tierDefaults}
        saving={updateDefaultsMutation.isPending}
        dialogError={dialogError}
        clearDialogError={clearDialogError}
        onClose={() => {
          setDefaultsOpen(false)
          clearDialogError()
        }}
        onSave={(changes) => {
          clearDialogError()
          updateDefaultsMutation.mutate(changes)
        }}
      />

      {/* License assignment dialog (Phase 10) — tier select pre-fills
          editable limit fields; assign / change / remove with explicit
          free-fallback confirmation */}
      <Dialog
        open={licenseTarget !== null}
        onClose={() => {
          setLicenseTarget(null)
          setRemovingLicense(false)
          clearDialogError()
        }}
        maxWidth="sm"
        fullWidth
        data-testid="license-dialog"
      >
        <DialogTitle>
          {t('platform.tenants.licenseTitle', { name: licenseTarget?.name ?? '' })}
        </DialogTitle>
        <DialogContent>
          {dialogError != null && (
            <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
          )}
          {removingLicense ? (
            <>
              <DialogContentText mb={2}>
                {t('platform.tenants.licenseRemoveWarning', {
                  tier: t(`platform.tenants.tierValue.${licenseTarget?.license?.tier ?? 'free'}`),
                })}
              </DialogContentText>
              <DialogContentText>
                {t('platform.tenants.licenseRemoveFallback')}
              </DialogContentText>
            </>
          ) : (
            <>
              <DialogContentText mb={2}>
                {t('platform.tenants.licenseHelp')}
              </DialogContentText>
              <TextField
                select
                label={t('platform.tenants.licenseTier')}
                value={licenseTier}
                onChange={(e) => handleTierChange(e.target.value as LicenseTier)}
                fullWidth
                margin="normal"
                data-testid="license-tier-select"
              >
                {TIER_ORDER.map((tier) => (
                  <MenuItem key={tier} value={tier}>
                    {t(`platform.tenants.tierValue.${tier}`)}
                  </MenuItem>
                ))}
              </TextField>
              <TextField
                label={t('platform.tenants.maxUsers')}
                type="number"
                value={licenseUsers}
                onChange={(e) => setLicenseUsers(Number(e.target.value))}
                fullWidth
                margin="normal"
                inputProps={{ min: 1 }}
                error={licenseUsers < 1}
                data-testid="license-max-users"
              />
              <TextField
                label={t('platform.tenants.maxAgentTypes')}
                type="number"
                value={licenseAgentTypes}
                onChange={(e) => setLicenseAgentTypes(Number(e.target.value))}
                fullWidth
                margin="normal"
                inputProps={{ min: 1 }}
                error={licenseAgentTypes < 1}
                data-testid="license-max-agent-types"
              />
              <TextField
                label={t('platform.tenants.monthlyExecutions')}
                type="number"
                value={licenseExecutions}
                onChange={(e) => setLicenseExecutions(Number(e.target.value))}
                fullWidth
                margin="normal"
                inputProps={{ min: 1 }}
                error={licenseExecutions < 1}
                data-testid="license-monthly-executions"
              />
              <TextField
                label={t('platform.tenants.maxBuiltinIdentities')}
                type="number"
                value={licenseBuiltin}
                onChange={(e) => setLicenseBuiltin(Number(e.target.value))}
                fullWidth
                margin="normal"
                inputProps={{ min: 0 }}
                error={licenseBuiltin < 0}
                data-testid="license-max-builtin"
              />
            </>
          )}
        </DialogContent>
        <DialogActions>
          {removingLicense ? (
            <>
              <Button
                onClick={() => {
                  setRemovingLicense(false)
                  clearDialogError()
                }}
              >
                {t('app.cancel')}
              </Button>
              <Button
                color="error"
                disabled={removeLicenseMutation.isPending}
                data-testid="license-remove-confirm"
                onClick={() => removeLicenseMutation.mutate()}
              >
                {t('platform.tenants.licenseRemoveConfirm')}
              </Button>
            </>
          ) : (
            <>
              {licenseTarget?.license && (
                <Button
                  color="error"
                  disabled={licenseMutation.isPending || removeLicenseMutation.isPending}
                  data-testid="license-remove-button"
                  onClick={() => {
                    clearDialogError()
                    setRemovingLicense(true)
                  }}
                >
                  {t('platform.tenants.licenseRemove')}
                </Button>
              )}
              <Button
                onClick={() => {
                  setLicenseTarget(null)
                  clearDialogError()
                }}
              >
                {t('app.cancel')}
              </Button>
              <Button
                variant="contained"
                disabled={!licenseInputsValid || licenseMutation.isPending}
                data-testid="license-save-button"
                onClick={() => licenseMutation.mutate()}
              >
                {licenseTarget?.license
                  ? t('platform.tenants.licenseChange')
                  : t('platform.tenants.licenseAssign')}
              </Button>
            </>
          )}
        </DialogActions>
      </Dialog>
    </Box>
  )
}

// ── Plan defaults dialog ────────────────────────────────────────────────────

interface PlanDefaultsDialogProps {
  open: boolean
  defaults: Record<LicenseTier, TierLimits>
  saving: boolean
  dialogError: unknown
  clearDialogError: () => void
  onClose: () => void
  onSave: (changes: { tier: LicenseTier; body: LicenseTierDefaultWrite }[]) => void
}

function PlanDefaultsDialog({
  open,
  defaults,
  saving,
  dialogError,
  clearDialogError,
  onClose,
  onSave,
}: PlanDefaultsDialogProps) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<Record<LicenseTier, TierLimits>>(() =>
    cloneTierDefaults(defaults),
  )
  const [seeded, setSeeded] = useState(false)

  // Re-seed the draft each time the dialog opens (defaults may have changed).
  if (open && !seeded) {
    setDraft(cloneTierDefaults(defaults))
    setSeeded(true)
  }
  if (!open && seeded) {
    setSeeded(false)
  }

  const setLimit = (tier: LicenseTier, key: keyof TierLimits, value: number) => {
    setDraft((prev) => ({ ...prev, [tier]: { ...prev[tier], [key]: value } }))
  }

  const valid = TIER_ORDER.every((tier) => {
    const limits = draft[tier]
    return (
      limits.max_users >= 1 &&
      limits.max_agent_types >= 1 &&
      limits.monthly_agent_executions >= 1 &&
      limits.max_builtin_agent_identities >= 0
    )
  })

  const changes = TIER_ORDER.filter(
    (tier) => JSON.stringify(draft[tier]) !== JSON.stringify(defaults[tier]),
  ).map((tier) => ({ tier, body: draft[tier] as LicenseTierDefaultWrite }))

  return (
    <Dialog
      open={open}
      onClose={() => {
        onClose()
        clearDialogError()
      }}
      maxWidth="md"
      fullWidth
      data-testid="plan-defaults-dialog"
    >
      <DialogTitle>{t('platform.tenants.defaults.title')}</DialogTitle>
      <DialogContent>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <DialogContentText mb={2}>{t('platform.tenants.defaults.help')}</DialogContentText>
        {TIER_ORDER.map((tier) => (
          <Box key={tier} mb={2} data-testid={`plan-defaults-${tier}`}>
            <Typography variant="subtitle1" mb={1}>
              {t(`platform.tenants.tierValue.${tier}`)}
            </Typography>
            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
                gap: 2,
              }}
            >
              <TextField
                size="small"
                label={t('platform.tenants.maxUsers')}
                type="number"
                value={draft[tier].max_users}
                onChange={(e) => setLimit(tier, 'max_users', Number(e.target.value))}
                inputProps={{ min: 1 }}
                error={draft[tier].max_users < 1}
                data-testid={`plan-default-${tier}-max-users`}
              />
              <TextField
                size="small"
                label={t('platform.tenants.maxAgentTypes')}
                type="number"
                value={draft[tier].max_agent_types}
                onChange={(e) => setLimit(tier, 'max_agent_types', Number(e.target.value))}
                inputProps={{ min: 1 }}
                error={draft[tier].max_agent_types < 1}
                data-testid={`plan-default-${tier}-max-agent-types`}
              />
              <TextField
                size="small"
                label={t('platform.tenants.monthlyExecutions')}
                type="number"
                value={draft[tier].monthly_agent_executions}
                onChange={(e) =>
                  setLimit(tier, 'monthly_agent_executions', Number(e.target.value))
                }
                inputProps={{ min: 1 }}
                error={draft[tier].monthly_agent_executions < 1}
                data-testid={`plan-default-${tier}-monthly-executions`}
              />
              <TextField
                size="small"
                label={t('platform.tenants.maxBuiltinIdentities')}
                type="number"
                value={draft[tier].max_builtin_agent_identities}
                onChange={(e) =>
                  setLimit(tier, 'max_builtin_agent_identities', Number(e.target.value))
                }
                inputProps={{ min: 0 }}
                error={draft[tier].max_builtin_agent_identities < 0}
                data-testid={`plan-default-${tier}-max-builtin`}
              />
            </Box>
          </Box>
        ))}
        <Typography variant="caption" color={valid ? 'text.secondary' : 'error'}>
          {t('platform.tenants.defaults.validation')}
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button
          onClick={() => {
            onClose()
            clearDialogError()
          }}
        >
          {t('app.cancel')}
        </Button>
        <Button
          variant="contained"
          disabled={!valid || changes.length === 0 || saving}
          data-testid="plan-defaults-save"
          onClick={() => onSave(changes)}
        >
          {saving && <CircularProgress size={16} sx={{ mr: 1 }} />}
          {t('platform.tenants.defaults.save')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

// ── Create/Edit form dialog ─────────────────────────────────────────────────

interface TenantFormDialogProps {
  dialog: TenantDialogState
  creating: boolean
  saving: boolean
  dialogError: unknown
  clearDialogError: () => void
  onClose: () => void
  onSubmit: (values: {
    create?: Parameters<typeof createTenant>[0]
    update?: Parameters<typeof updateTenant>[1]
  }) => void
}

function TenantFormDialog({
  dialog,
  creating,
  saving,
  dialogError,
  clearDialogError,
  onClose,
  onSubmit,
}: TenantFormDialogProps) {
  const { t } = useTranslation()
  const editing = dialog.mode === 'edit' ? dialog.tenant : null
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [contactName, setContactName] = useState('')
  const [contactEmail, setContactEmail] = useState('')
  const [createTier, setCreateTier] = useState<LicenseTier>('free')
  const [initializedFor, setInitializedFor] = useState<string | null>(null)

  // Re-seed fields when the dialog target changes
  if (dialog.open && initializedFor !== (editing?.id ?? '__create__')) {
    setName(editing?.name ?? '')
    setSlug(editing?.slug ?? '')
    setContactName(editing?.admin_contact_name ?? '')
    setContactEmail(editing?.admin_contact_email ?? '')
    setCreateTier('free')
    setInitializedFor(editing?.id ?? '__create__')
  }

  return (
    <Dialog
      open={dialog.open}
      onClose={() => {
        onClose()
        clearDialogError()
        setInitializedFor(null)
      }}
    >
      <DialogTitle>
        {editing ? t('platform.tenants.editTitle') : t('platform.tenants.createTitle')}
      </DialogTitle>
      <DialogContent>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <TextField
          label={t('platform.tenants.name')}
          value={name}
          onChange={(e) => setName(e.target.value)}
          fullWidth
          margin="normal"
          data-testid="tenant-name-input"
        />
        <TextField
          label={t('platform.tenants.slug')}
          value={slug}
          onChange={(e) => setSlug(e.target.value)}
          fullWidth
          margin="normal"
          disabled={editing !== null}
          helperText={t('platform.tenants.slugHelp')}
          data-testid="tenant-slug-input"
        />
        {!editing && (
          <>
            <TextField
              select
              label={t('platform.tenants.createTier')}
              value={createTier}
              onChange={(e) => setCreateTier(e.target.value as LicenseTier)}
              fullWidth
              margin="normal"
              data-testid="tenant-create-tier"
            >
              {TIER_ORDER.map((tier) => (
                <MenuItem key={tier} value={tier}>
                  {t(`platform.tenants.tierValue.${tier}`)}
                </MenuItem>
              ))}
            </TextField>
            <Typography variant="caption" color="text.secondary">
              {t('platform.tenants.createTierNote')}
            </Typography>
          </>
        )}
        <TextField
          label={t('platform.tenants.adminContactName')}
          value={contactName}
          onChange={(e) => setContactName(e.target.value)}
          fullWidth
          margin="normal"
        />
        <TextField
          label={t('platform.tenants.adminContactEmail')}
          value={contactEmail}
          onChange={(e) => setContactEmail(e.target.value)}
          fullWidth
          margin="normal"
          type="email"
        />
      </DialogContent>
      <DialogActions>
        <Button
          onClick={() => {
            onClose()
            clearDialogError()
            setInitializedFor(null)
          }}
        >
          {t('app.cancel')}
        </Button>
        <Button
          variant="contained"
          disabled={creating || saving || !name.trim() || (!editing && !slug.trim())}
          onClick={() =>
            editing
              ? onSubmit({
                  update: {
                    name: name.trim(),
                    admin_contact_name: contactName.trim() || null,
                    admin_contact_email: contactEmail.trim() || null,
                  },
                })
              : onSubmit({
                  create: {
                    name: name.trim(),
                    slug: slug.trim().toLowerCase(),
                    admin_contact_name: contactName.trim() || null,
                    admin_contact_email: contactEmail.trim() || null,
                    license_tier: createTier,
                  },
                })
          }
        >
          {(creating || saving) && <CircularProgress size={16} sx={{ mr: 1 }} />}
          {t('app.save')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}
