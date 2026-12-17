import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  Paper,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material'
import UploadFileIcon from '@mui/icons-material/UploadFile'
import HelpOutlineIcon from '@mui/icons-material/HelpOutline'
import CheckIcon from '@mui/icons-material/Check'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import {
  useApiIntegration,
  useApiIntegrationVersions,
  useCompareApiVersion,
  useFetchSpecFromUrl,
  useSaveApiVersion,
} from '../../hooks/useApiIntegrations'
import type {
  ApiIntegrationVersionSummary,
  ApiOperation,
  ApiVersionCompareResult,
} from '../../types'
import {
  candidateOperationsFromCompare,
  changedFactLabel,
  countExposedOperations,
  extractErrorMessages,
  extractErrorText,
  normalizeChanges,
  type NormalizedChanges,
  versionExposedCount,
} from './apiIntegrationUtils'
import {
  OperationCurationRow,
  OperationCurationToolbar,
  type OperationExposureFilter,
  filterOperations,
} from './ApiOperationsCurationStep'
import { VersionActivationDialog } from './VersionActivationDialog'
import { VersionHelpDialog } from './VersionHelpDialog'

function changeColor(type: string): 'success' | 'error' | 'warning' | 'default' {
  if (type === 'added') return 'success'
  if (type === 'removed') return 'error'
  if (type === 'modified') return 'warning'
  return 'default'
}

function changeLabel(t: (key: string) => string, type: string): string {
  if (type === 'added') return t('apiIntegrations.upgrade.changed.added')
  if (type === 'removed') return t('apiIntegrations.upgrade.changed.removed')
  return t('apiIntegrations.upgrade.changed.modified')
}

export interface UpgradeSourcePanelProps {
  activeVersion: ApiIntegrationVersionSummary | null
  specText: string
  onSpecTextChange: (text: string) => void
  sourceUrl: string
  onSourceUrlChange: (value: string) => void
  onCompare: () => void
  comparing: boolean
  rejectedError: string | null
}

/** Source panel: active version metadata + paste/upload candidate spec + compare. */
export function UpgradeSourcePanel({
  activeVersion,
  specText,
  onSpecTextChange,
  sourceUrl,
  onSourceUrlChange,
  onCompare,
  comparing,
  rejectedError,
}: UpgradeSourcePanelProps) {
  const { t } = useTranslation()
  const fetchSpec = useFetchSpecFromUrl()
  const [uploadedName, setUploadedName] = useState<string | null>(null)
  const [urlErrors, setUrlErrors] = useState<string[]>([])

  const handleFetchFromUrl = async () => {
    const url = sourceUrl.trim()
    if (!url) return
    try {
      setUrlErrors([])
      const fetched = await fetchSpec.mutateAsync({ url })
      onSpecTextChange(fetched.content)
      onSourceUrlChange(fetched.source_url)
      setUploadedName(null)
    } catch (err) {
      setUrlErrors(
        extractErrorMessages(err, t('apiIntegrations.specSource.fetchFailedTitle')),
      )
    }
  }

  const handleFile = (file: File | null) => {
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => {
      onSpecTextChange(String(reader.result ?? ''))
      setUploadedName(file.name)
    }
    reader.readAsText(file)
  }

  return (
    <Paper variant="outlined" sx={{ p: 2.5 }}>
      <Box display="flex" alignItems="center" gap={0.5} mb={2}>
        <Typography variant="h6">{t('apiIntegrations.upgrade.source.title')}</Typography>
        <HelpPopover
          ariaLabel={t('apiIntegrations.upgrade.source.help.open')}
          title={t('apiIntegrations.upgrade.source.help.title')}
          testId="upgrade-source-help"
        >
          <p>{t('apiIntegrations.upgrade.source.subtitle')}</p>
          <p>{t('apiIntegrations.specSource.urlHint')}</p>
          <p>
            {t('apiIntegrations.specSource.savedUrlHint', {
              number: activeVersion?.version_number ?? '—',
            })}
          </p>
          <p>{t('apiIntegrations.upgrade.source.hint')}</p>
        </HelpPopover>
      </Box>

      <Typography variant="body2" sx={{ mb: 2 }}>
        {t('apiIntegrations.upgrade.currentSummary', {
          specTitle: activeVersion?.spec_title ?? '—',
          specVersion: activeVersion?.spec_version ?? '—',
          versionLabel: activeVersion
            ? t('apiIntegrations.wizard.specImport.existing.versionLabel', {
                number: activeVersion.version_number,
              })
            : t('apiIntegrations.upgrade.noActiveLabel'),
          baseUrl: activeVersion?.base_url ?? '—',
        })}
      </Typography>

      {rejectedError && (
        <Alert severity="error" sx={{ mb: 2 }}>
          <Typography variant="subtitle2">
            {t('apiIntegrations.upgrade.rejectedTitle')}
          </Typography>
          <Typography variant="body2">{rejectedError}</Typography>
        </Alert>
      )}

      {urlErrors.length > 0 && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {urlErrors.map((message, idx) => (
            <Typography key={`${message}-${idx}`} variant="body2">
              {message}
            </Typography>
          ))}
        </Alert>
      )}

      <Stack spacing={1.5}>
        <Box display="flex" gap={1.5} alignItems="flex-start" flexWrap="wrap">
          <TextField
            label={t('apiIntegrations.specSource.urlLabel')}
            value={sourceUrl}
            onChange={(event) => {
              onSourceUrlChange(event.target.value)
              if (urlErrors.length > 0) setUrlErrors([])
            }}
            placeholder={t('apiIntegrations.specSource.urlPlaceholder')}
            size="small"
            fullWidth
          />
          <Button
            variant="outlined"
            size="small"
            onClick={() => void handleFetchFromUrl()}
            disabled={!sourceUrl.trim() || fetchSpec.isPending || comparing}
            sx={{ mt: 0.25, flexShrink: 0 }}
          >
            {fetchSpec.isPending
              ? t('apiIntegrations.specSource.loadingFromUrl')
              : t('apiIntegrations.specSource.loadFromUrl')}
          </Button>
        </Box>
        <TextField
          label={t('apiIntegrations.upgrade.source.documentLabel')}
          value={specText}
          onChange={(event) => onSpecTextChange(event.target.value)}
          placeholder={t('apiIntegrations.upgrade.source.placeholder')}
          multiline
          minRows={12}
          fullWidth
          slotProps={{ input: { sx: { fontFamily: 'monospace', fontSize: '0.8rem' } } }}
        />
        <Box display="flex" gap={1.5} alignItems="center" flexWrap="wrap">
          <Button variant="outlined" size="small" component="label" startIcon={<UploadFileIcon />}>
            {t('apiIntegrations.upgrade.source.upload')}
            <input
              type="file"
              hidden
              accept=".json,.yaml,.yml"
              onChange={(event) => {
                handleFile(event.target.files?.[0] ?? null)
                event.target.value = ''
              }}
            />
          </Button>
          {uploadedName && (
            <Typography variant="caption" color="text.secondary">
              {t('apiIntegrations.upgrade.source.uploadLoaded', { name: uploadedName })}
            </Typography>
          )}
          <Button
            variant="contained"
            size="small"
            onClick={onCompare}
            disabled={comparing || fetchSpec.isPending || (!specText.trim() && !sourceUrl.trim())}
          >
            {comparing
              ? t('apiIntegrations.upgrade.source.comparing')
              : t('apiIntegrations.upgrade.source.compare')}
          </Button>
        </Box>
      </Stack>
    </Paper>
  )
}

export interface ChangedOperationsListProps {
  changes: NormalizedChanges
}

/** Concise changed-operations list: added/removed/modified only (unchanged excluded). */
export function ChangedOperationsList({ changes }: ChangedOperationsListProps) {
  const { t } = useTranslation()

  if (changes.total === 0) {
    return <Alert severity="info">{t('apiIntegrations.upgrade.noChangesDetected')}</Alert>
  }

  const rows = [
    ...changes.added,
    ...changes.removed,
    ...changes.modified,
  ]

  return (
    <Box>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap mb={1.5}>
        <Chip
          label={t('apiIntegrations.upgrade.changed.countsAdded', {
            count: changes.counts.added,
          })}
          color="success"
          size="small"
        />
        <Chip
          label={t('apiIntegrations.upgrade.changed.countsRemoved', {
            count: changes.counts.removed,
          })}
          color="error"
          size="small"
        />
        <Chip
          label={t('apiIntegrations.upgrade.changed.countsModified', {
            count: changes.counts.modified,
          })}
          color="warning"
          size="small"
        />
      </Stack>
      <Stack spacing={0.75}>
        {rows.map((item) => {
          const facts =
            item.changed_facts.length > 0
              ? item.changed_facts
              : item.change_type === 'added'
                ? [t('apiIntegrations.upgrade.changed.addedLabel')]
                : item.change_type === 'removed'
                  ? [t('apiIntegrations.upgrade.changed.removedLabel')]
                  : []
          const factText = facts
            .map((fact) => {
              if (
                fact === t('apiIntegrations.upgrade.changed.addedLabel') ||
                fact === t('apiIntegrations.upgrade.changed.removedLabel')
              ) {
                return fact
              }
              return changedFactLabel(t, fact)
            })
            .filter(Boolean)
            .join(' · ')
          return (
            <Paper
              key={`${item.change_type}:${item.operation_key}`}
              variant="outlined"
              sx={{ p: 1 }}
            >
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Chip
                  label={changeLabel(t, item.change_type)}
                  color={changeColor(item.change_type)}
                  size="small"
                />
                <Chip
                  label={String(item.method).toUpperCase()}
                  size="small"
                  variant="outlined"
                  sx={{ fontFamily: 'monospace' }}
                />
                <Typography variant="body2" component="code" sx={{ wordBreak: 'break-all' }}>
                  {item.path}
                </Typography>
                {item.summary && (
                  <Typography variant="body2" fontWeight={500}>
                    {item.summary}
                  </Typography>
                )}
                {factText && (
                  <Typography variant="caption" color="text.secondary">
                    {factText}
                  </Typography>
                )}
                <Typography variant="caption" color="text.disabled" component="code">
                  {item.operation_id || item.operation_key}
                </Typography>
              </Stack>
            </Paper>
          )
        })}
      </Stack>
    </Box>
  )
}

export interface UpgradeOperationsEditorProps {
  operations: ApiOperation[]
  onChange: (operations: ApiOperation[]) => void
  addedKeys: Set<string>
}

/** Normal operation controls (filters/search/bulk/exposure/description) for the candidate version. */
export function UpgradeOperationsEditor({
  operations,
  onChange,
  addedKeys,
}: UpgradeOperationsEditorProps) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState<OperationExposureFilter>('all')
  const [search, setSearch] = useState('')

  const filtered = useMemo(
    () => filterOperations(operations, filter, search),
    [operations, filter, search],
  )
  const exposed = countExposedOperations(operations)
  const hidden = operations.length - exposed

  const toggle = useCallback(
    (target: ApiOperation) => {
      onChange(
        operations.map((op) =>
          op.operation_key === target.operation_key
            ? { ...op, is_selected: !op.is_selected }
            : op,
        ),
      )
    },
    [operations, onChange],
  )

  const changeDescription = useCallback(
    (target: ApiOperation, value: string) => {
      onChange(
        operations.map((op) =>
          op.operation_key === target.operation_key
            ? {
                ...op,
                curated_description: value,
                effective_description: value.trim() || op.api_description || null,
              }
            : op,
        ),
      )
    },
    [operations, onChange],
  )

  const bulk = useCallback(
    (select: boolean) => {
      const keys = new Set(filtered.map((op) => op.operation_key))
      onChange(
        operations.map((op) =>
          keys.has(op.operation_key) ? { ...op, is_selected: select } : op,
        ),
      )
    },
    [filtered, operations, onChange],
  )

  return (
    <Box>
      <OperationCurationToolbar
        filter={filter}
        onFilterChange={setFilter}
        counts={{ all: operations.length, exposed, notExposed: hidden }}
        search={search}
        onSearchChange={setSearch}
        onExposeAllShown={() => bulk(true)}
        onHideAllShown={() => bulk(false)}
      />
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
        {t('apiIntegrations.wizard.operations.metaExposed', {
          exposed,
          hidden,
          total: operations.length,
        })}
      </Typography>
      {filtered.length === 0 ? (
        <Box py={3} textAlign="center">
          <Typography variant="subtitle2">
            {t('apiIntegrations.wizard.operations.noMatchTitle')}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {t('apiIntegrations.wizard.operations.noMatchHint')}
          </Typography>
        </Box>
      ) : (
        <Stack spacing={1}>
          {filtered.map((op) => (
            <OperationCurationRow
              key={op.operation_key}
              operation={op}
              added={addedKeys.has(op.operation_key)}
              onToggle={toggle}
              onDescriptionChange={changeDescription}
              descriptionLabel={t('apiIntegrations.upgrade.operations.descriptionLabel')}
            />
          ))}
        </Stack>
      )}
    </Box>
  )
}

export function ApiSpecUpgradePage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { integrationId: routeIntegrationId } = useParams<{ integrationId: string }>()
  const integrationId = routeIntegrationId ?? ''
  const detailQuery = useApiIntegration(integrationId)
  const versionsQuery = useApiIntegrationVersions(integrationId)
  const compareMutation = useCompareApiVersion()
  const saveMutation = useSaveApiVersion()

  const [step, setStep] = useState<'source' | 'curate'>('source')
  const [specText, setSpecText] = useState('')
  const [sourceUrl, setSourceUrl] = useState('')
  const [candidate, setCandidate] = useState<ApiVersionCompareResult | null>(null)
  const [candidateOps, setCandidateOps] = useState<ApiOperation[]>([])
  const [compareError, setCompareError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [noChangeNotice, setNoChangeNotice] = useState(false)
  const [savedNotice, setSavedNotice] = useState<string | null>(null)
  const [helpOpen, setHelpOpen] = useState(false)
  const [activating, setActivating] = useState<ApiIntegrationVersionSummary | null>(null)
  const activatedRef = useRef<ApiIntegrationVersionSummary | null>(null)
  const sourceUrlInitRef = useRef<string | null>(null)

  const detail = detailQuery.data
  const versions = useMemo(() => {
    const source = versionsQuery.data ?? detail?.versions ?? []
    return source.slice().sort((a, b) => a.version_number - b.version_number)
  }, [versionsQuery.data, detail?.versions])
  const activeVersion =
    versions.find((v) => v.status === 'active') ?? detail?.active_version ?? null
  const nextVersionNumber =
    (versions.length > 0
      ? Math.max(...versions.map((v) => v.version_number))
      : activeVersion?.version_number ?? 0) + 1

  const changes = useMemo(
    () =>
      candidate
        ? normalizeChanges(candidate)
        : {
            added: [],
            removed: [],
            modified: [],
            counts: { added: 0, removed: 0, modified: 0, unchanged: 0 },
            total: 0,
          },
    [candidate],
  )
  const addedKeys = useMemo(
    () => new Set(changes.added.map((item) => item.operation_key)),
    [changes.added],
  )

  // Prefill the saved source URL from the active version for one-click re-retrieval.
  useEffect(() => {
    if (!activeVersion) return
    if (sourceUrlInitRef.current === activeVersion.id) return
    sourceUrlInitRef.current = activeVersion.id
    setSourceUrl(activeVersion.source_url ?? '')
  }, [activeVersion])

  const handleCompare = async () => {
    const trimmedContent = specText.trim()
    const trimmedUrl = sourceUrl.trim()
    if (!integrationId || (!trimmedContent && !trimmedUrl)) return
    try {
      setCompareError(null)
      setSaveError(null)
      setNoChangeNotice(false)
      setSavedNotice(null)
      const result = await compareMutation.mutateAsync({
        integrationId,
        content: specText,
        sourceUrl: trimmedUrl || undefined,
      })
      const previewChanges = normalizeChanges(result)
      if (previewChanges.total === 0) {
        // Identical specification: no new version and no operation-editing step.
        setCandidate(null)
        setCandidateOps([])
        setStep('source')
        setNoChangeNotice(true)
        return
      }
      const ops = candidateOperationsFromCompare(result)
      setCandidate(result)
      setCandidateOps(ops)
      setStep('curate')
    } catch (err) {
      setCandidate(null)
      setCandidateOps([])
      setCompareError(
        extractErrorText(err, t('apiIntegrations.upgrade.compareErrorTitle')),
      )
    }
  }

  const handleSave = async () => {
    if (!integrationId || !candidate) return
    try {
      setSaveError(null)
      setNoChangeNotice(false)
      setSavedNotice(null)
      const result = await saveMutation.mutateAsync({
        integrationId,
        content: specText,
        sourceUrl: sourceUrl.trim() || undefined,
        operations: candidateOps.map((op) => ({
          operation_key: op.operation_key,
          operation_id: op.operation_id ?? null,
          is_selected: op.is_selected,
          curated_description: (op.curated_description ?? '').trim() || null,
        })),
      })
      const createdVersion = result.version ?? result.created_version ?? null
      const changed =
        createdVersion != null &&
        result.changed !== false &&
        result.created !== false &&
        result.no_changes !== true
      if (!changed || !createdVersion) {
        setNoChangeNotice(true)
        return
      }
      setActivating(createdVersion)
    } catch (err) {
      setSaveError(extractErrorText(err, t('apiIntegrations.upgrade.saveErrorTitle')))
    }
  }

  const clearCandidate = () => {
    setCandidate(null)
    setCandidateOps([])
    setStep('source')
    setSpecText('')
    setCompareError(null)
    setSaveError(null)
    setNoChangeNotice(false)
  }

  const handleChooseDifferent = () => {
    setStep('source')
    setCandidate(null)
    setCandidateOps([])
    setCompareError(null)
    setSaveError(null)
    setNoChangeNotice(false)
  }

  const handleActivationClose = () => {
    const activatedVersion = activatedRef.current
    activatedRef.current = null
    const savedVersion = activating
    setActivating(null)
    if (activatedVersion) {
      clearCandidate()
      setSavedNotice(
        t('apiIntegrations.upgrade.activatedNotice', {
          version: activatedVersion.version_number,
          count: versionExposedCount(activatedVersion),
        }),
      )
      return
    }
    if (savedVersion) {
      const activePart = activeVersion
        ? t('apiIntegrations.upgrade.savedActivePart', {
            number: activeVersion.version_number,
          })
        : t('apiIntegrations.upgrade.savedNoActivePart')
      clearCandidate()
      setSavedNotice(
        t('apiIntegrations.upgrade.savedNotice', {
          version: savedVersion.version_number,
          activePart,
        }),
      )
    }
  }

  if (detailQuery.isLoading && !detail) {
    return <CircularProgress />
  }

  const subtitle = detail
    ? t('apiIntegrations.upgrade.subtitle', {
        name: detail.name,
        slug: detail.slug,
        activeLabel: activeVersion
          ? t('apiIntegrations.upgrade.activeLabel', {
              number: activeVersion.version_number,
            })
          : t('apiIntegrations.upgrade.noActiveLabel'),
        specTitle: activeVersion?.spec_title ?? detail.active_version?.spec_title ?? '—',
        specVersion:
          activeVersion?.spec_version ?? detail.active_version?.spec_version ?? '—',
      })
    : ''

  return (
    <Box sx={{ pb: 14 }}>
      <Button size="small" onClick={() => navigate('/api-integrations')} sx={{ mb: 1 }}>
        ← {t('apiIntegrations.upgrade.backToList')}
      </Button>
      <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2} mb={2}>
        <Box>
          <Typography variant="h4" fontWeight={700}>
            {t('apiIntegrations.upgrade.title')}
          </Typography>
          {subtitle && (
            <Typography variant="body2" color="text.secondary">
              {subtitle}
            </Typography>
          )}
        </Box>
        <Box display="flex" alignItems="center" gap={1}>
          <Chip
            label={
              step === 'curate'
                ? t('apiIntegrations.upgrade.badgeCurate')
                : t('apiIntegrations.upgrade.badgeSource')
            }
            color={step === 'curate' ? 'warning' : 'default'}
            size="small"
            variant="outlined"
          />
          <Tooltip title={t('apiIntegrations.catalogue.help.open')}>
            <IconButton
              aria-label={t('apiIntegrations.catalogue.help.open')}
              onClick={() => setHelpOpen(true)}
              size="small"
            >
              <HelpOutlineIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      </Box>

      {detailQuery.error != null && (
        <PermissionDeniedAlert error={detailQuery.error} fallbackMessage={t('app.error')} />
      )}

      {savedNotice && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setSavedNotice(null)}>
          {savedNotice}
        </Alert>
      )}
      {noChangeNotice && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          <strong>{t('apiIntegrations.upgrade.noChangesTitle')}</strong>{' '}
          {t('apiIntegrations.upgrade.noChangesBody')}
        </Alert>
      )}
      {saveError && (
        <Alert severity="error" sx={{ mb: 2 }}>
          <Typography variant="subtitle2">
            {t('apiIntegrations.upgrade.saveErrorTitle')}
          </Typography>
          <Typography variant="body2">{saveError}</Typography>
        </Alert>
      )}

      {step === 'source' && (
        <UpgradeSourcePanel
          activeVersion={activeVersion}
          specText={specText}
          onSpecTextChange={(value) => {
            setSpecText(value)
            setCompareError(null)
            setSavedNotice(null)
          }}
          sourceUrl={sourceUrl}
          onSourceUrlChange={(value) => {
            setSourceUrl(value)
            setCompareError(null)
            setNoChangeNotice(false)
            setSavedNotice(null)
          }}
          onCompare={() => void handleCompare()}
          comparing={compareMutation.isPending}
          rejectedError={compareError}
        />
      )}

      {step === 'curate' && candidate && (
        <Stack spacing={2}>
          <Paper variant="outlined" sx={{ p: 2.5 }}>
            <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2} mb={1.5}>
              <Box>
                <Typography variant="h6">
                  {t('apiIntegrations.upgrade.changed.title')}
                </Typography>
              </Box>
              <Tooltip title={t('apiIntegrations.catalogue.help.open')}>
                <IconButton
                  size="small"
                  aria-label={t('apiIntegrations.catalogue.help.open')}
                  onClick={() => setHelpOpen(true)}
                >
                  <HelpOutlineIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            </Box>
            <ChangedOperationsList changes={changes} />
          </Paper>

          <Paper variant="outlined" sx={{ p: 2.5 }}>
            <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2} mb={1.5}>
              <Box>
                <Typography variant="h6">
                  {t('apiIntegrations.upgrade.operations.title', {
                    number: nextVersionNumber,
                  })}
                </Typography>
              </Box>
              <Tooltip title={t('apiIntegrations.catalogue.help.open')}>
                <IconButton
                  size="small"
                  aria-label={t('apiIntegrations.catalogue.help.open')}
                  onClick={() => setHelpOpen(true)}
                >
                  <HelpOutlineIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            </Box>
            <UpgradeOperationsEditor
              operations={candidateOps}
              onChange={setCandidateOps}
              addedKeys={addedKeys}
            />
          </Paper>

          <Box display="flex" justifyContent="flex-end" alignItems="center" gap={1.5} flexWrap="wrap">
            <Box display="flex" gap={1} flexWrap="wrap">
              <Button variant="outlined" onClick={handleChooseDifferent}>
                {t('apiIntegrations.upgrade.chooseDifferent')}
              </Button>
              <Button onClick={() => navigate('/api-integrations')}>
                {t('apiIntegrations.upgrade.cancel')}
              </Button>
              <Button
                variant="contained"
                startIcon={<CheckIcon />}
                onClick={() => void handleSave()}
                disabled={saveMutation.isPending}
              >
                {saveMutation.isPending
                  ? t('apiIntegrations.upgrade.saving')
                  : t('apiIntegrations.upgrade.save')}
              </Button>
            </Box>
          </Box>
        </Stack>
      )}

      <VersionHelpDialog open={helpOpen} onClose={() => setHelpOpen(false)} />

      <VersionActivationDialog
        open={activating != null}
        integrationId={integrationId}
        integrationName={detail?.name ?? ''}
        version={activating}
        origin="upgrade"
        onClose={handleActivationClose}
        onActivated={(version) => {
          activatedRef.current = version
        }}
      />
    </Box>
  )
}

export default ApiSpecUpgradePage
