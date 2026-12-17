import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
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
  IconButton,
  Paper,
  Stack,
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
import ListAltIcon from '@mui/icons-material/ListAlt'
import UploadIcon from '@mui/icons-material/Upload'
import StorageIcon from '@mui/icons-material/Storage'
import DeleteIcon from '@mui/icons-material/Delete'
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew'
import VisibilityIcon from '@mui/icons-material/Visibility'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  useApiIntegrations,
  useDeactivateApiIntegration,
  useActivateApiIntegration,
  useDeleteApiIntegration,
} from '../../hooks/useApiIntegrations'
import type { ApiIntegrationSummary } from '../../types'
import {
  formatDateTime,
  integrationActiveVersionNumber,
  integrationCatalogueCount,
  integrationExposedCount,
  integrationSessionCount,
  integrationStatusColor,
  integrationUpdatedAt,
  versionStatusLabel,
} from './apiIntegrationUtils'
import { ApiOperationCatalogueDialog } from './ApiOperationCatalogueDialog'
import { ApiSessionsDialog } from './ApiSessionsPanel'

export interface DeleteApiIntegrationDialogProps {
  open: boolean
  integration: ApiIntegrationSummary | null
  onClose: () => void
  onDeleted?: () => void
}

/** Delete confirmation dialog with impact warning and standard dialog error display. */
export function DeleteApiIntegrationDialog({
  open,
  integration,
  onClose,
  onDeleted,
}: DeleteApiIntegrationDialogProps) {
  const { t } = useTranslation()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const deleteIntegration = useDeleteApiIntegration()

  useEffect(() => {
    if (open) clearDialogError()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, integration?.id])

  const close = () => {
    clearDialogError()
    onClose()
  }

  const handleDelete = async () => {
    if (!integration) return
    try {
      clearDialogError()
      await deleteIntegration.mutateAsync({ integrationId: integration.id })
      clearDialogError()
      onDeleted?.()
      onClose()
    } catch (err) {
      setDialogError(err)
    }
  }

  const exposed = integration ? integrationExposedCount(integration) : 0
  const sessions = integration ? integrationSessionCount(integration) : 0

  return (
    <Dialog open={open} onClose={close} maxWidth="sm" fullWidth>
      <DialogTitle>
        {t('apiIntegrations.deleteDialog.title')}
        <Typography variant="body2" color="text.secondary">
          {t('apiIntegrations.deleteDialog.subtitle')}
        </Typography>
      </DialogTitle>
      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        {integration && (
          <Stack spacing={2}>
            <Typography variant="body2">
              {t('apiIntegrations.deleteDialog.confirmBody', {
                name: integration.name,
                slug: integration.slug,
              })}
            </Typography>
            {exposed > 0 ? (
              <Alert severity="warning">
                {t('apiIntegrations.deleteDialog.impactTools', { count: exposed })}{' '}
                {t('apiIntegrations.deleteDialog.impactSessions', { count: sessions })}
              </Alert>
            ) : (
              <Alert severity="info">{t('apiIntegrations.deleteDialog.draftImpact')}</Alert>
            )}
            <Typography variant="body2" color="text.secondary">
              {t('apiIntegrations.deleteDialog.slugReuse', { slug: integration.slug })}
            </Typography>
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={deleteIntegration.isPending}>
          {t('apiIntegrations.deleteDialog.cancel')}
        </Button>
        <Button
          color="error"
          variant="contained"
          onClick={() => void handleDelete()}
          disabled={deleteIntegration.isPending || !integration}
        >
          {t('apiIntegrations.deleteDialog.confirm')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export function ApiIntegrationsListPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { data: integrations, isLoading, error } = useApiIntegrations()
  const deactivate = useDeactivateApiIntegration()
  const activate = useActivateApiIntegration()
  const [actionError, setActionError] = useState<unknown>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<ApiIntegrationSummary | null>(null)
  const [catalogueTarget, setCatalogueTarget] = useState<ApiIntegrationSummary | null>(null)
  const [sessionsTarget, setSessionsTarget] = useState<ApiIntegrationSummary | null>(null)

  const list = integrations ?? []
  const activeCount = list.filter((it) => it.status === 'active').length
  const draftCount = list.filter((it) => it.status === 'draft').length

  const handleToggleLifecycle = async (integration: ApiIntegrationSummary) => {
    try {
      setActionError(null)
      setNotice(null)
      if (integration.status === 'active') {
        await deactivate.mutateAsync({ integrationId: integration.id })
        setNotice(t('apiIntegrations.notices.deactivated'))
      } else {
        await activate.mutateAsync({ integrationId: integration.id })
        setNotice(t('apiIntegrations.notices.reactivated'))
      }
    } catch (err) {
      setActionError(err)
    }
  }

  return (
    <Box>
      <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2} mb={2}>
        <Box>
          <Box display="flex" alignItems="center" gap={0.5}>
            <Typography variant="h4" fontWeight={700}>
              {t('apiIntegrations.title')}
            </Typography>
            <HelpPopover
              ariaLabel={t('apiIntegrations.help.open')}
              title={t('apiIntegrations.help.title')}
              testId="api-integrations-page-help"
            >
              <p>{t('apiIntegrations.subtitle')}</p>
              <p>{t('apiIntegrations.hint')}</p>
              <p>{t('apiIntegrations.emptyBody')}</p>
            </HelpPopover>
          </Box>
        </Box>
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={() => navigate('/api-integrations/new')}
        >
          {t('apiIntegrations.create')}
        </Button>
      </Box>

      <Box mb={1.5}>
        <Typography variant="body2" color="text.secondary">
          {t('apiIntegrations.counts', {
            total: list.length,
            active: activeCount,
            draft: draftCount,
          })}
        </Typography>
      </Box>

      {isLoading && <CircularProgress />}
      {error != null && <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />}
      {actionError != null && (
        <PermissionDeniedAlert error={actionError} fallbackMessage={t('app.error')} />
      )}
      {notice && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setNotice(null)}>
          {notice}
        </Alert>
      )}

      {!isLoading && !error && (
        <TableContainer component={Paper}>
          <Table>
            <TableHead>
              <TableRow>
                <TableCell>{t('apiIntegrations.columns.name')}</TableCell>
                <TableCell>{t('apiIntegrations.columns.status')}</TableCell>
                <TableCell>{t('apiIntegrations.columns.sessions')}</TableCell>
                <TableCell>{t('apiIntegrations.columns.exposedTools')}</TableCell>
                <TableCell>{t('apiIntegrations.columns.lastUpdated')}</TableCell>
                <TableCell align="right">{t('apiIntegrations.columns.actions')}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {list.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6}>
                    <Box textAlign="center" py={4}>
                      <Typography variant="subtitle1" fontWeight={600}>
                        {t('apiIntegrations.emptyTitle')}
                      </Typography>
                      <Button
                        variant="contained"
                        startIcon={<AddIcon />}
                        onClick={() => navigate('/api-integrations/new')}
                      >
                        {t('apiIntegrations.create')}
                      </Button>
                    </Box>
                  </TableCell>
                </TableRow>
              )}
              {list.map((integration) => {
                const versionNumber = integrationActiveVersionNumber(integration)
                const exposed = integrationExposedCount(integration)
                const catalogue = integrationCatalogueCount(integration)
                const versionIndicator =
                  versionNumber != null
                    ? t('apiIntegrations.versionActive', { number: versionNumber })
                    : integration.status === 'draft'
                      ? t('apiIntegrations.draftNoActiveVersion')
                      : (integration.version_count ?? 0) > 0
                        ? t('apiIntegrations.draftNoActiveVersion')
                        : t('apiIntegrations.noVersion')
                return (
                  <TableRow key={integration.id} hover>
                    <TableCell>
                      <Typography variant="body2" fontWeight={600}>
                        {integration.name}
                      </Typography>
                      <Typography variant="caption" color="text.secondary" component="span">
                        <code>{integration.slug}</code>
                      </Typography>
                      {integration.description && (
                        <Typography variant="caption" color="text.secondary" display="block">
                          {integration.description}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>
                      <Chip
                        label={versionStatusLabel(t, integration.status)}
                        color={integrationStatusColor(integration.status)}
                        size="small"
                      />
                    </TableCell>
                    <TableCell>{integrationSessionCount(integration)}</TableCell>
                    <TableCell>
                      {integration.status === 'active' ? (
                        <Typography variant="body2">
                          {t('apiIntegrations.exposedOfCatalogue', {
                            exposed,
                            catalogue,
                          })}
                        </Typography>
                      ) : (
                        <>
                          0{' '}
                          <Typography variant="caption" color="text.secondary" component="span">
                            {t('apiIntegrations.selectedOfCatalogue', {
                              selected: exposed,
                              catalogue,
                            })}
                          </Typography>
                        </>
                      )}
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">
                        {formatDateTime(integrationUpdatedAt(integration))}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">
                        {versionIndicator}
                      </Typography>
                    </TableCell>
                    <TableCell align="right">
                      <Tooltip title={t('apiIntegrations.actions.openEdit')}>
                        <IconButton
                          size="small"
                          aria-label={t('apiIntegrations.actions.openEdit')}
                          onClick={() => navigate(`/api-integrations/${integration.id}/edit`)}
                        >
                          <EditIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title={t('apiIntegrations.actions.catalogue')}>
                        <IconButton
                          size="small"
                          aria-label={t('apiIntegrations.actions.catalogue')}
                          onClick={() => setCatalogueTarget(integration)}
                        >
                          <ListAltIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title={t('apiIntegrations.actions.upgrade')}>
                        <IconButton
                          size="small"
                          aria-label={t('apiIntegrations.actions.upgrade')}
                          onClick={() => navigate(`/api-integrations/${integration.id}/upgrade`)}
                        >
                          <UploadIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title={t('apiIntegrations.actions.sessions')}>
                        <IconButton
                          size="small"
                          aria-label={t('apiIntegrations.actions.sessions')}
                          onClick={() => setSessionsTarget(integration)}
                        >
                          <StorageIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      {(integration.status === 'active' || integration.status === 'inactive') && (
                        <Tooltip
                          title={
                            integration.status === 'active'
                              ? t('apiIntegrations.actions.deactivate')
                              : t('apiIntegrations.actions.reactivate')
                          }
                        >
                          <IconButton
                            size="small"
                            aria-label={
                              integration.status === 'active'
                                ? t('apiIntegrations.actions.deactivate')
                                : t('apiIntegrations.actions.reactivate')
                            }
                            onClick={() => void handleToggleLifecycle(integration)}
                          >
                            {integration.status === 'active' ? (
                              <PowerSettingsNewIcon fontSize="small" />
                            ) : (
                              <VisibilityIcon fontSize="small" />
                            )}
                          </IconButton>
                        </Tooltip>
                      )}
                      <Tooltip title={t('apiIntegrations.actions.delete')}>
                        <IconButton
                          size="small"
                          color="error"
                          aria-label={t('apiIntegrations.actions.delete')}
                          onClick={() => setDeleteTarget(integration)}
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <DeleteApiIntegrationDialog
        open={deleteTarget != null}
        integration={deleteTarget}
        onClose={() => setDeleteTarget(null)}
      />

      <ApiOperationCatalogueDialog
        open={catalogueTarget != null}
        integrationId={catalogueTarget?.id ?? null}
        integrationName={catalogueTarget?.name}
        onClose={() => setCatalogueTarget(null)}
        onUpgrade={() => {
          if (catalogueTarget) {
            const id = catalogueTarget.id
            setCatalogueTarget(null)
            navigate(`/api-integrations/${id}/upgrade`)
          }
        }}
      />

      <ApiSessionsDialog
        open={sessionsTarget != null}
        integrationId={sessionsTarget?.id ?? null}
        integrationName={sessionsTarget?.name}
        integrationSlug={sessionsTarget?.slug}
        onClose={() => setSessionsTarget(null)}
      />
    </Box>
  )
}

export default ApiIntegrationsListPage
