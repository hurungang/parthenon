import { useEffect, useMemo, useState } from 'react'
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
  InputAdornment,
  Paper,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material'
import CloseIcon from '@mui/icons-material/Close'
import HelpOutlineIcon from '@mui/icons-material/HelpOutline'
import SearchIcon from '@mui/icons-material/Search'
import PlayArrowIcon from '@mui/icons-material/PlayArrow'
import UploadIcon from '@mui/icons-material/Upload'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  useApiIntegration,
  useApiIntegrationVersion,
  useApiIntegrationVersions,
  useSetApiOperationExposure,
} from '../../hooks/useApiIntegrations'
import type {
  ApiIntegrationVersionDetail,
  ApiIntegrationVersionSummary,
  ApiOperation,
} from '../../types'
import {
  countExposedOperations,
  formatDateTime,
  operationDisplayKey,
  operationEffectiveDescription,
  versionExposedCount,
  versionIsEditable,
  versionStatusColor,
  versionStatusLabel,
  versionTotalCount,
} from './apiIntegrationUtils'
import { VersionActivationDialog } from './VersionActivationDialog'
import { VersionHelpDialog } from './VersionHelpDialog'
import { ApiOperationTestDialog } from './ApiOperationTestDialog'
import { OperationSchemaPreview } from './ApiOperationsCurationStep'

export type CatalogueFilter = 'all' | 'exposed' | 'not_exposed'

function methodColor(method: string): 'primary' | 'success' | 'warning' | 'error' | 'default' {
  const upper = method.toUpperCase()
  if (upper === 'GET') return 'success'
  if (upper === 'POST') return 'primary'
  if (upper === 'PUT' || upper === 'PATCH') return 'warning'
  if (upper === 'DELETE') return 'error'
  return 'default'
}

function matchesOperationSearch(op: ApiOperation, query: string): boolean {
  if (!query) return true
  const needle = query.trim().toLowerCase()
  if (!needle) return true
  return [
    op.summary ?? '',
    op.path ?? '',
    op.operation_key ?? '',
    op.operation_id ?? '',
    op.method ?? '',
    op.tool_name ?? '',
    operationEffectiveDescription(op),
  ]
    .join(' ')
    .toLowerCase()
    .includes(needle)
}

export interface CatalogueFilterBarProps {
  filter: CatalogueFilter
  onFilterChange: (filter: CatalogueFilter) => void
  counts: { all: number; exposed: number; notExposed: number }
  search: string
  onSearchChange: (value: string) => void
}

export function CatalogueFilterBar({
  filter,
  onFilterChange,
  counts,
  search,
  onSearchChange,
}: CatalogueFilterBarProps) {
  const { t } = useTranslation()
  return (
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }} mb={1.5}>
      <ToggleButtonGroup
        size="small"
        exclusive
        value={filter}
        onChange={(_event, value: CatalogueFilter | null) => {
          if (value) onFilterChange(value)
        }}
      >
        <ToggleButton value="all">
          {t('apiIntegrations.catalogue.filters.all')} ({counts.all})
        </ToggleButton>
        <ToggleButton value="exposed">
          {t('apiIntegrations.catalogue.filters.exposed')} ({counts.exposed})
        </ToggleButton>
        <ToggleButton value="not_exposed">
          {t('apiIntegrations.catalogue.filters.notExposed')} ({counts.notExposed})
        </ToggleButton>
      </ToggleButtonGroup>
      <TextField
        size="small"
        value={search}
        onChange={(event) => onSearchChange(event.target.value)}
        placeholder={t('apiIntegrations.catalogue.searchPlaceholder')}
        sx={{ flex: 1, minWidth: 220 }}
        InputProps={{
          startAdornment: (
            <InputAdornment position="start">
              <SearchIcon fontSize="small" />
            </InputAdornment>
          ),
        }}
      />
    </Stack>
  )
}

export interface CatalogueOperationRowProps {
  operation: ApiOperation
  editable: boolean
  pending?: boolean
  onToggle: (operation: ApiOperation) => void
  onTest?: (operation: ApiOperation) => void
}

export function CatalogueOperationRow({
  operation,
  editable,
  pending = false,
  onToggle,
  onTest,
}: CatalogueOperationRowProps) {
  const { t } = useTranslation()
  const description = operationEffectiveDescription(operation)
  const name = operation.summary || operationDisplayKey(operation)
  const switchTooltip = !editable
    ? t('apiIntegrations.catalogue.switch.viewOnly')
    : operation.is_selected
      ? t('apiIntegrations.catalogue.switch.hide')
      : t('apiIntegrations.catalogue.switch.expose')

  return (
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Box display="flex" justifyContent="space-between" gap={2} alignItems="flex-start">
        <Box flex={1} minWidth={0}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <Chip
              label={operation.method.toUpperCase()}
              color={methodColor(operation.method)}
              size="small"
              sx={{ fontFamily: 'monospace', fontWeight: 700, minWidth: 62 }}
            />
            <Typography variant="subtitle2" component="code" fontWeight={700} sx={{ wordBreak: 'break-all' }}>
              {operation.path}
            </Typography>
            {operation.summary && (
              <Typography variant="caption" color="text.secondary">
                {operation.summary}
              </Typography>
            )}
            {operation.is_selected && (
              <Typography variant="caption" color="text.secondary" component="code">
                {operation.tool_name}
              </Typography>
            )}
          </Stack>
          <Typography
            variant="body2"
            color={description ? 'text.primary' : 'text.secondary'}
            sx={{ mt: 0.75 }}
          >
            {description || t('apiIntegrations.catalogue.missingDescription')}
          </Typography>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mt: 1 }}>
            <Chip
              label={
                operation.is_selected
                  ? t('apiIntegrations.catalogue.exposedChip')
                  : t('apiIntegrations.catalogue.hiddenChip')
              }
              color={operation.is_selected ? 'success' : 'default'}
              size="small"
            />
            {(operation.skill_binding_count ?? 0) > 0 && (
              <Chip
                label={t('apiIntegrations.catalogue.boundBy', {
                  count: operation.skill_binding_count,
                })}
                color="secondary"
                size="small"
                variant="outlined"
              />
            )}
          </Stack>
          <Box sx={{ mt: 0.5 }}>
            <OperationSchemaPreview operation={operation} />
          </Box>
        </Box>
        <Box textAlign="right" flexShrink={0}>
          <Stack direction="row" spacing={0.5} alignItems="center" justifyContent="flex-end">
            {onTest && (
              <Tooltip title={t('apiIntegrations.catalogue.testTool')}>
                <IconButton
                  size="small"
                  color="primary"
                  aria-label={t('apiIntegrations.catalogue.testTool')}
                  onClick={() => onTest(operation)}
                >
                  <PlayArrowIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
            <Tooltip title={switchTooltip}>
              <span>
                <Switch
                  size="small"
                  checked={operation.is_selected}
                  disabled={!editable || pending}
                  onChange={() => onToggle(operation)}
                  slotProps={{
                    input: {
                      'aria-label': operation.is_selected
                        ? t('apiIntegrations.catalogue.switch.hideAria', { name })
                        : t('apiIntegrations.catalogue.switch.exposeAria', { name }),
                    },
                  }}
                />
              </span>
            </Tooltip>
          </Stack>
        </Box>
      </Box>
    </Paper>
  )
}

export interface VersionListTableProps {
  versions: ApiIntegrationVersionSummary[]
  selectedVersionId: string | null
  onView: (version: ApiIntegrationVersionSummary) => void
  onActivate: (version: ApiIntegrationVersionSummary) => void
  onHelp?: () => void
}

export function VersionListTable({
  versions,
  selectedVersionId,
  onView,
  onActivate,
  onHelp,
}: VersionListTableProps) {
  const { t } = useTranslation()
  return (
    <Box sx={{ mt: 2.5 }}>
      <Stack direction="row" spacing={0.5} alignItems="center" mb={1}>
        <Typography variant="subtitle2" fontWeight={600}>
          {t('apiIntegrations.catalogue.versions.title')}
        </Typography>
        {onHelp && (
          <Tooltip title={t('apiIntegrations.catalogue.versions.helpTitle')}>
            <IconButton
              size="small"
              aria-label={t('apiIntegrations.catalogue.help.open')}
              onClick={onHelp}
            >
              <HelpOutlineIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        )}
      </Stack>
      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>{t('apiIntegrations.catalogue.versions.columns.version')}</TableCell>
              <TableCell>{t('apiIntegrations.catalogue.versions.columns.operations')}</TableCell>
              <TableCell>{t('apiIntegrations.catalogue.versions.columns.created')}</TableCell>
              <TableCell>{t('apiIntegrations.catalogue.versions.columns.activated')}</TableCell>
              <TableCell align="right">
                {t('apiIntegrations.catalogue.versions.columns.actions')}
              </TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {versions.map((version) => {
              const isViewing = version.id === selectedVersionId
              const createdBy = version.created_by_name ?? version.created_by_id ?? '—'
              const activatedBy = version.activated_by_name ?? version.activated_by_id
              return (
                <TableRow key={version.id} selected={isViewing}>
                  <TableCell>
                    <Stack direction="row" spacing={0.75} alignItems="center">
                      <Typography variant="body2" fontWeight={600}>
                        {t('apiIntegrations.catalogue.versions.versionLabel', {
                          number: version.version_number,
                        })}
                      </Typography>
                      <Chip
                        label={versionStatusLabel(t, version.status)}
                        color={versionStatusColor(version.status)}
                        size="small"
                      />
                    </Stack>
                  </TableCell>
                  <TableCell>
                    {t('apiIntegrations.catalogue.versions.exposedOfTotal', {
                      exposed: versionExposedCount(version),
                      total: versionTotalCount(version),
                    })}
                  </TableCell>
                  <TableCell>
                    <Typography variant="body2">{createdBy}</Typography>
                    <Typography variant="caption" color="text.secondary">
                      {formatDateTime(version.created_at)}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    {activatedBy ? (
                      <>
                        <Typography variant="body2">{activatedBy}</Typography>
                        <Typography variant="caption" color="text.secondary">
                          {formatDateTime(version.activated_at)}
                        </Typography>
                      </>
                    ) : (
                      '—'
                    )}
                  </TableCell>
                  <TableCell align="right">
                    {isViewing ? (
                      <Typography variant="caption" color="text.secondary">
                        {t('apiIntegrations.catalogue.versions.viewing')}
                      </Typography>
                    ) : (
                      <Button size="small" onClick={() => onView(version)}>
                        {t('apiIntegrations.catalogue.versions.view')}
                      </Button>
                    )}
                    {version.status !== 'active' && (
                      <Button size="small" variant="outlined" onClick={() => onActivate(version)}>
                        {t('apiIntegrations.catalogue.versions.activate')}
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </TableContainer>
    </Box>
  )
}

export interface ApiOperationCatalogueDialogProps {
  open: boolean
  integrationId: string | null
  integrationName?: string
  onClose: () => void
  onUpgrade?: () => void
}

export function ApiOperationCatalogueDialog({
  open,
  integrationId,
  integrationName,
  onClose,
  onUpgrade,
}: ApiOperationCatalogueDialogProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { dialogError, setDialogError, clearDialogError } = useDialogErrorHandler()
  const detailQuery = useApiIntegration(open ? integrationId : null)
  const versionsQuery = useApiIntegrationVersions(open ? integrationId : null)
  const setExposure = useSetApiOperationExposure()

  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null)
  const [filter, setFilter] = useState<CatalogueFilter>('all')
  const [search, setSearch] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [pendingOpKey, setPendingOpKey] = useState<string | null>(null)
  const [helpOpen, setHelpOpen] = useState(false)
  const [activationTarget, setActivationTarget] =
    useState<ApiIntegrationVersionSummary | null>(null)
  const [testingOperation, setTestingOperation] = useState<ApiOperation | null>(null)

  const versionDetailQuery = useApiIntegrationVersion(
    open ? integrationId : null,
    open ? selectedVersionId : null,
  )

  const detail = detailQuery.data
  const versions = useMemo(() => {
    const source = versionsQuery.data ?? detail?.versions ?? []
    return source.slice().sort((a, b) => a.version_number - b.version_number)
  }, [versionsQuery.data, detail?.versions])

  const versionIdsKey = versions.map((v) => v.id).join(',')

  useEffect(() => {
    if (!open) {
      setSelectedVersionId(null)
      setFilter('all')
      setSearch('')
      setNotice(null)
      setPendingOpKey(null)
      setHelpOpen(false)
      setActivationTarget(null)
      setTestingOperation(null)
      clearDialogError()
      return
    }
    if (versions.length === 0) return
    const stillExists = selectedVersionId && versions.some((v) => v.id === selectedVersionId)
    if (stillExists) return
    const fallback =
      versions.find((v) => v.status === 'active') ??
      versions.slice().sort((a, b) => b.version_number - a.version_number)[0]
    setSelectedVersionId(fallback?.id ?? null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, integrationId, versionIdsKey])

  const selectedSummary = versions.find((v) => v.id === selectedVersionId) ?? null
  const versionDetail: ApiIntegrationVersionDetail | undefined =
    versionDetailQuery.data && versionDetailQuery.data.id === selectedVersionId
      ? versionDetailQuery.data
      : undefined
  const version = versionDetail ?? selectedSummary
  const detailCatalogue =
    detail?.catalogue_version_id === selectedVersionId
      ? detail?.catalogue ?? detail?.operations
      : detail?.operations
  const operations: ApiOperation[] =
    versionDetail?.operations ??
    selectedSummary?.operations ??
    detailCatalogue ??
    []
  const editable = versionIsEditable(version, versions)

  const exposedCount = countExposedOperations(operations)
  const hiddenCount = operations.length - exposedCount
  const filteredOperations = useMemo(
    () =>
      operations.filter((op) => {
        if (filter === 'exposed' && !op.is_selected) return false
        if (filter === 'not_exposed' && op.is_selected) return false
        return matchesOperationSearch(op, search)
      }),
    [operations, filter, search],
  )

  const close = () => {
    clearDialogError()
    onClose()
  }

  const handleToggle = async (op: ApiOperation) => {
    if (!editable || !version || !integrationId) return
    const next = !op.is_selected
    setPendingOpKey(op.operation_key)
    try {
      clearDialogError()
      setNotice(null)
      await setExposure.mutateAsync({
        integrationId,
        versionId: version.id,
        operationKey: op.operation_key,
        operationId: op.operation_id ?? null,
        isSelected: next,
      })
      const summary = op.summary || operationDisplayKey(op)
      const code = op.tool_name || operationDisplayKey(op)
      if (version.status === 'active') {
        setNotice(
          next
            ? t('apiIntegrations.catalogue.toggleNotice.exposedActive', { summary, code })
            : t('apiIntegrations.catalogue.toggleNotice.hiddenActive', {
                summary,
                code,
                bindings: op.skill_binding_count ?? 0,
              }),
        )
      } else {
        setNotice(
          next
            ? t('apiIntegrations.catalogue.toggleNotice.enabledDraft', {
                summary,
                version: version.version_number,
              })
            : t('apiIntegrations.catalogue.toggleNotice.disabledDraft', {
                summary,
                version: version.version_number,
              }),
        )
      }
    } catch (err) {
      setDialogError(err)
    } finally {
      setPendingOpKey(null)
    }
  }

  const goUpgrade = () => {
    if (onUpgrade) {
      onUpgrade()
      return
    }
    if (integrationId) {
      close()
      navigate(`/api-integrations/${integrationId}/upgrade`)
    }
  }

  const loadingVersions = versionsQuery.isLoading || detailQuery.isLoading
  const loadingVersion = versionDetailQuery.isLoading && !!selectedVersionId
  const error = detailQuery.error ?? versionsQuery.error ?? versionDetailQuery.error

  return (
    <>
      <Dialog open={open} onClose={close} maxWidth="lg" fullWidth>
        <DialogTitle>
          <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={1}>
            <Box>
              <Typography variant="h6">
                {t('apiIntegrations.catalogue.title', {
                  name: integrationName ?? detail?.name ?? '',
                })}
              </Typography>
              {version && (
                <Typography variant="body2" color="text.secondary">
                  {t('apiIntegrations.catalogue.subtitle', {
                    number: version.version_number,
                    status: versionStatusLabel(t, version.status),
                  })}
                </Typography>
              )}
            </Box>
            <Box display="flex" alignItems="center" gap={0.5}>
              <Tooltip title={t('apiIntegrations.catalogue.help.open')}>
                <IconButton
                  size="small"
                  aria-label={t('apiIntegrations.catalogue.help.open')}
                  onClick={() => setHelpOpen(true)}
                >
                  <HelpOutlineIcon fontSize="small" />
                </IconButton>
              </Tooltip>
              <IconButton size="small" aria-label={t('apiIntegrations.catalogue.close')} onClick={close}>
                <CloseIcon />
              </IconButton>
            </Box>
          </Box>
        </DialogTitle>
        <DialogContent dividers>
          {dialogError != null && (
            <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
          )}
          {error != null && (
            <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />
          )}
          {notice && (
            <Alert severity="success" sx={{ mb: 2 }} onClose={() => setNotice(null)}>
              {notice}
            </Alert>
          )}

          {(loadingVersions || loadingVersion) && <CircularProgress size={24} />}

          {!loadingVersions && versions.length === 0 && (
            <Typography variant="body2" color="text.secondary">
              {t('apiIntegrations.catalogue.empty')}
            </Typography>
          )}

          {version && (
            <>
              {!editable && (
                <Alert
                  severity="warning"
                  sx={{ mb: 2 }}
                  action={
                    <Button
                      size="small"
                      variant="outlined"
                      onClick={() => setActivationTarget(version as ApiIntegrationVersionSummary)}
                    >
                      {t('apiIntegrations.catalogue.activateVersion', {
                        number: version.version_number,
                      })}
                    </Button>
                  }
                >
                  {t('apiIntegrations.catalogue.viewOnlyBanner', {
                    number: version.version_number,
                    status: versionStatusLabel(t, version.status),
                  })}
                </Alert>
              )}
              {editable && version.status !== 'active' && (
                <Alert
                  severity="info"
                  sx={{ mb: 2 }}
                  action={
                    <Button
                      size="small"
                      variant="outlined"
                      onClick={() => setActivationTarget(version as ApiIntegrationVersionSummary)}
                    >
                      {t('apiIntegrations.catalogue.activateVersion', {
                        number: version.version_number,
                      })}
                    </Button>
                  }
                >
                  <strong>{t('apiIntegrations.catalogue.noticeDraftTitle')}</strong>
                </Alert>
              )}

              <CatalogueFilterBar
                filter={filter}
                onFilterChange={setFilter}
                counts={{
                  all: operations.length,
                  exposed: exposedCount,
                  notExposed: hiddenCount,
                }}
                search={search}
                onSearchChange={setSearch}
              />
              <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
                {t('apiIntegrations.catalogue.stats', {
                  total: operations.length,
                  version: version.version_number,
                  exposed: exposedCount,
                  hidden: hiddenCount,
                })}
                {filteredOperations.length !== operations.length
                  ? t('apiIntegrations.catalogue.statsFiltered', {
                      shown: filteredOperations.length,
                    })
                  : ''}
              </Typography>

              {filteredOperations.length === 0 ? (
                <Box py={3} textAlign="center">
                  <Typography variant="subtitle2">
                    {t('apiIntegrations.catalogue.noMatchTitle')}
                  </Typography>
                  <Typography variant="body2" color="text.secondary">
                    {t('apiIntegrations.catalogue.noMatchHint')}
                  </Typography>
                </Box>
              ) : (
                <Stack spacing={1}>
                  {filteredOperations.map((op) => (
                    <CatalogueOperationRow
                      key={op.operation_key}
                      operation={op}
                      editable={editable}
                      pending={pendingOpKey === op.operation_key}
                      onToggle={(operation) => void handleToggle(operation)}
                      onTest={(operation) => setTestingOperation(operation)}
                    />
                  ))}
                </Stack>
              )}
            </>
          )}

          {versions.length > 0 && (
            <VersionListTable
              versions={versions}
              selectedVersionId={selectedVersionId}
              onView={(target) => {
                setSelectedVersionId(target.id)
                setFilter('all')
                setSearch('')
                setNotice(null)
              }}
              onActivate={(target) => setActivationTarget(target)}
              onHelp={() => setHelpOpen(true)}
            />
          )}
        </DialogContent>
        <DialogActions>
          <Box flex={1}>
            {version && (
              <Typography variant="caption" color="text.secondary">
                {editable
                  ? t('apiIntegrations.catalogue.footer.changesSavedImmediately')
                  : t('apiIntegrations.catalogue.footer.viewOnly')}
              </Typography>
            )}
          </Box>
          <Button
            variant="outlined"
            startIcon={<UploadIcon />}
            onClick={goUpgrade}
            disabled={!integrationId}
          >
            {t('apiIntegrations.catalogue.footer.upgrade')}
          </Button>
          <Button variant="contained" onClick={close}>
            {t('apiIntegrations.catalogue.footer.done')}
          </Button>
        </DialogActions>
      </Dialog>

      <VersionHelpDialog open={helpOpen} onClose={() => setHelpOpen(false)} />

      <ApiOperationTestDialog
        open={!!testingOperation && !!integrationId && !!version}
        integrationId={integrationId ?? ''}
        versionId={version?.id ?? ''}
        versionNumber={version?.version_number}
        operation={testingOperation}
        onClose={() => setTestingOperation(null)}
      />

      <VersionActivationDialog
        open={activationTarget != null}
        integrationId={integrationId ?? ''}
        integrationName={integrationName ?? detail?.name ?? ''}
        version={activationTarget}
        origin="versions"
        onClose={() => setActivationTarget(null)}
        onActivated={(activated) => {
          if (activated) setSelectedVersionId(activated.id)
          setNotice(
            t('apiIntegrations.upgrade.activatedNotice', {
              version: activated?.version_number ?? '',
              count: activated ? versionExposedCount(activated) : 0,
            }),
          )
        }}
      />
    </>
  )
}

export default ApiOperationCatalogueDialog
