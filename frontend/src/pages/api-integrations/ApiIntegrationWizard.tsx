import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Paper,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material'
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew'
import CheckIcon from '@mui/icons-material/Check'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { HelpPopover } from '../../components/common/HelpPopover'
import {
  useApiIntegration,
  useApiIntegrations,
  useApiIntegrationSessions,
  useApiIntegrationVersion,
  useApiIntegrationVersions,
  useCreateApiIntegration,
  useDeactivateApiIntegration,
  useImportApiSpec,
  useUpdateApiIntegration,
  useUpdateApiVersionOperations,
} from '../../hooks/useApiIntegrations'
import type {
  ApiInitialSpecImportResult,
  ApiIntegrationVersionSummary,
  ApiOperation,
  ApiSession,
} from '../../types'
import {
  RESERVED_SLUGS,
  SLUG_PATTERN,
  countExposedOperations,
  extractErrorMessages,
  extractErrorText,
  findEditableVersion,
  integrationStatusColor,
  normalizeOperationList,
  operationEffectiveDescription,
  slugify,
  versionStatusLabel,
  versionTotalCount,
} from './apiIntegrationUtils'
import { SpecImportStep } from './ApiSpecImportStep'
import { OperationsCurationStep } from './ApiOperationsCurationStep'
import { ApiSessionsPanel } from './ApiSessionsPanel'
import { VersionActivationDialog } from './VersionActivationDialog'

const STEP_KEYS = [
  'apiIntegrations.wizard.steps.basicInfo',
  'apiIntegrations.wizard.steps.specImport',
  'apiIntegrations.wizard.steps.operations',
  'apiIntegrations.wizard.steps.sessions',
  'apiIntegrations.wizard.steps.review',
]

export interface WizardStepperProps {
  currentStep: number
  isReachable: (step: number) => boolean
  onSelect: (step: number) => void
}

/** Non-linear wizard stepper; unreachable steps are disabled with a tooltip. */
export function WizardStepper({ currentStep, isReachable, onSelect }: WizardStepperProps) {
  const { t } = useTranslation()
  return (
    <Box
      display="flex"
      alignItems="center"
      flexWrap="wrap"
      gap={1}
      mb={3}
      component="nav"
      aria-label={t('apiIntegrations.wizard.titleCreate')}
    >
      {STEP_KEYS.map((key, index) => {
        const stepNumber = index + 1
        const active = stepNumber === currentStep
        const done = stepNumber < currentStep
        const reachable = isReachable(stepNumber)
        const tooltip = reachable
          ? t('apiIntegrations.wizard.stepGoTooltip', { step: stepNumber })
          : t('apiIntegrations.wizard.stepLockedTooltip')
        return (
          <Box key={key} display="flex" alignItems="center" gap={1}>
            <Tooltip title={tooltip}>
              <span>
                <Button
                  size="small"
                  variant={active ? 'contained' : 'outlined'}
                  color={active ? 'primary' : 'inherit'}
                  disabled={!reachable}
                  onClick={() => onSelect(stepNumber)}
                  startIcon={
                    done ? (
                      <CheckIcon fontSize="small" />
                    ) : (
                      <Box component="span" fontWeight={700}>
                        {stepNumber}
                      </Box>
                    )
                  }
                  aria-current={active ? 'step' : undefined}
                >
                  {t(key)}
                </Button>
              </span>
            </Tooltip>
            {stepNumber < STEP_KEYS.length && (
              <Box width={16} height={2} bgcolor="divider" aria-hidden="true" />
            )}
          </Box>
        )
      })}
    </Box>
  )
}

export interface BasicInfoStepProps {
  name: string
  slug: string
  description: string
  nameError: string | null
  slugError: string | null
  serverError: string | null
  slugDisabled?: boolean
  onNameChange: (value: string) => void
  onSlugChange: (value: string) => void
  onDescriptionChange: (value: string) => void
}

/** Wizard step 1: name, slug with tool-namespace preview, description. */
export function BasicInfoStep({
  name,
  slug,
  description,
  nameError,
  slugError,
  serverError,
  slugDisabled = false,
  onNameChange,
  onSlugChange,
  onDescriptionChange,
}: BasicInfoStepProps) {
  const { t } = useTranslation()
  const preview = `${slug || '<slug>'}____<operation>`
  return (
    <Paper variant="outlined" sx={{ p: 2.5 }}>
      <Box display="flex" alignItems="center" gap={0.5} mb={2}>
        <Typography variant="h6">{t('apiIntegrations.wizard.basicInfo.title')}</Typography>
        <HelpPopover
          ariaLabel={t('apiIntegrations.wizard.basicInfo.help.open')}
          title={t('apiIntegrations.wizard.basicInfo.help.title')}
          testId="wizard-basic-info-help"
        >
          <p>{t('apiIntegrations.wizard.basicInfo.subtitle')}</p>
          <p>{t('apiIntegrations.wizard.basicInfo.slugHint')}</p>
          <p>{t('apiIntegrations.wizard.basicInfo.descriptionHint')}</p>
        </HelpPopover>
      </Box>
      {serverError && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {serverError}
        </Alert>
      )}
      <Stack spacing={2}>
        <TextField
          label={t('app.name')}
          value={name}
          onChange={(event) => onNameChange(event.target.value)}
          placeholder={t('apiIntegrations.wizard.basicInfo.namePlaceholder')}
          required
          fullWidth
          size="small"
          error={!!nameError}
          helperText={nameError ?? undefined}
        />
        <TextField
          label={t('apiIntegrations.wizard.basicInfo.slugLabel')}
          value={slug}
          onChange={(event) => onSlugChange(event.target.value.toLowerCase())}
          placeholder={t('apiIntegrations.wizard.basicInfo.slugPlaceholder')}
          required
          fullWidth
          size="small"
          disabled={slugDisabled}
          error={!!slugError}
          helperText={
            slugError
              ? slugError
              : t('apiIntegrations.wizard.basicInfo.slugPreview', { preview })
          }
          slotProps={{ input: { sx: { fontFamily: 'monospace' } } }}
        />
        <TextField
          label={t('app.description')}
          value={description}
          onChange={(event) => onDescriptionChange(event.target.value)}
          placeholder={t('apiIntegrations.wizard.basicInfo.descriptionPlaceholder')}
          multiline
          minRows={3}
          fullWidth
          size="small"
        />
      </Stack>
    </Paper>
  )
}

export interface ReviewFinishStepProps {
  name: string
  slug: string
  description: string
  specTitle: string | null
  specVersion: string | null
  baseUrl: string | null
  catalogueCount: number
  exposedOperations: ApiOperation[]
  sessions: ApiSession[]
  isActiveEdit: boolean
  versionNumber: number | null
  warnings: string[]
  activationErrors: string[]
  onGoToSessions?: () => void
  onGoToBasicInfo?: () => void
}

/** Wizard step 5: configuration summary with warnings before activation. */
export function ReviewFinishStep({
  name,
  slug,
  description,
  specTitle,
  specVersion,
  baseUrl,
  catalogueCount,
  exposedOperations,
  sessions,
  isActiveEdit,
  versionNumber,
  warnings,
  activationErrors,
  onGoToSessions,
  onGoToBasicInfo,
}: ReviewFinishStepProps) {
  const { t } = useTranslation()
  const missingDescription = exposedOperations.filter(
    (op) => !operationEffectiveDescription(op),
  ).length
  const configuredSessions = sessions.filter(
    (s) => s.auth_type === 'none' || s.credentials_configured === true || s.is_configured === true,
  ).length
  const unconfiguredSessions = sessions.filter(
    (s) => s.auth_type !== 'none' && s.credentials_configured !== true && s.is_configured !== true,
  ).length

  return (
    <Paper variant="outlined" sx={{ p: 2.5 }}>
      <Box display="flex" alignItems="center" gap={0.5} mb={2}>
        <Typography variant="h6">{t('apiIntegrations.wizard.review.title')}</Typography>
        <HelpPopover
          ariaLabel={t('apiIntegrations.wizard.review.help.open')}
          title={t('apiIntegrations.wizard.review.help.title')}
          testId="wizard-review-help"
        >
          <p>{t('apiIntegrations.wizard.review.subtitle')}</p>
          <p>{t('apiIntegrations.wizard.review.clickHint')}</p>
          <p>
            <strong>
              {isActiveEdit
                ? t('apiIntegrations.wizard.review.editActiveTitle')
                : t('apiIntegrations.wizard.review.draftNoticeTitle')}
            </strong>{' '}
            {isActiveEdit
              ? t('apiIntegrations.wizard.review.editActiveBody', {
                  version: versionNumber ?? '—',
                })
              : t('apiIntegrations.wizard.review.draftNoticeBody')}
          </p>
        </HelpPopover>
      </Box>

      {activationErrors.length > 0 && (
        <Alert severity="error" sx={{ mb: 2 }}>
          <Typography variant="subtitle2">
            {t('apiIntegrations.wizard.review.activateErrorsTitle')}
          </Typography>
          {activationErrors.map((message, idx) => (
            <Typography key={`${message}-${idx}`} variant="body2">
              {message}
            </Typography>
          ))}
          <Box display="flex" gap={1} mt={1}>
            {onGoToSessions && (
              <Button size="small" variant="outlined" onClick={onGoToSessions}>
                {t('apiIntegrations.wizard.review.goToSessions')}
              </Button>
            )}
            {onGoToBasicInfo && (
              <Button size="small" variant="outlined" onClick={onGoToBasicInfo}>
                {t('apiIntegrations.wizard.review.goToBasicInfo')}
              </Button>
            )}
          </Box>
        </Alert>
      )}

      {warnings.length > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          <Typography variant="subtitle2">
            {t('apiIntegrations.wizard.review.warningTitle')}
          </Typography>
          {warnings.map((warning) => (
            <Typography key={warning} variant="body2">
              • {warning}
            </Typography>
          ))}
        </Alert>
      )}

      <Stack spacing={2.5}>
        <Box>
          <Typography variant="subtitle2" fontWeight={600} gutterBottom>
            {t('apiIntegrations.wizard.review.basicTitle')}
          </Typography>
          <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={1}>
            <Typography variant="body2">
              <strong>{t('app.name')}:</strong> {name || '—'}
            </Typography>
            <Typography variant="body2">
              <strong>{t('apiIntegrations.wizard.basicInfo.slugLabel')}:</strong>{' '}
              <code>{slug || '—'}</code>
            </Typography>
            <Typography variant="body2">
              <strong>{t('apiIntegrations.wizard.review.toolNamespace')}:</strong>{' '}
              <code>{`${slug || '<slug>'}____<operation>`}</code>
            </Typography>
            <Typography variant="body2">
              <strong>{t('app.description')}:</strong> {description || '—'}
            </Typography>
          </Box>
        </Box>

        <Box>
          <Typography variant="subtitle2" fontWeight={600} gutterBottom>
            {t('apiIntegrations.wizard.review.specificationTitle')}
          </Typography>
          <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={1}>
            <Typography variant="body2">
              <strong>{t('apiIntegrations.wizard.specImport.metadata.title')}:</strong>{' '}
              {specTitle ?? '—'}
            </Typography>
            <Typography variant="body2">
              <strong>{t('apiIntegrations.wizard.specImport.metadata.version')}:</strong>{' '}
              {specVersion ?? '—'}
            </Typography>
            <Typography variant="body2" sx={{ wordBreak: 'break-all' }}>
              <strong>{t('apiIntegrations.wizard.specImport.metadata.baseUrl')}:</strong>{' '}
              {baseUrl ?? '—'}
            </Typography>
            <Typography variant="body2">
              <strong>{t('apiIntegrations.wizard.specImport.metadata.operations')}:</strong>{' '}
              {t('apiIntegrations.wizard.review.operationsCount', {
                total: catalogueCount,
                exposed: exposedOperations.length,
              })}
            </Typography>
          </Box>
        </Box>

        <Box>
          <Typography variant="subtitle2" fontWeight={600} gutterBottom>
            {t('apiIntegrations.wizard.review.exposedTitle', {
              count: exposedOperations.length,
            })}
          </Typography>
          {exposedOperations.length === 0 ? (
            <Typography variant="body2" color="text.secondary">
              {t('apiIntegrations.wizard.review.noExposed')}
            </Typography>
          ) : (
            <Stack spacing={1}>
              {exposedOperations.map((op) => {
                const desc = operationEffectiveDescription(op)
                return (
                  <Paper key={op.operation_key} variant="outlined" sx={{ p: 1 }}>
                    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                      <Chip label={op.method.toUpperCase()} size="small" />
                      <Typography variant="body2" component="code">
                        {op.tool_name}
                      </Typography>
                      {op.summary && <Typography variant="body2">{op.summary}</Typography>}
                    </Stack>
                    <Typography
                      variant="caption"
                      color={desc ? 'text.secondary' : 'warning.main'}
                      display="block"
                    >
                      {desc || t('apiIntegrations.wizard.review.noDescription')}
                    </Typography>
                  </Paper>
                )
              })}
            </Stack>
          )}
        </Box>

        <Box>
          <Typography variant="subtitle2" fontWeight={600} gutterBottom>
            {t('apiIntegrations.wizard.review.sessionsTitle', { count: sessions.length })}
          </Typography>
          {sessions.length === 0 ? (
            <Alert severity="info">{t('apiIntegrations.wizard.review.noSessions')}</Alert>
          ) : (
            <Stack spacing={0.75}>
              {sessions.map((session) => {
                const configured =
                  session.auth_type === 'none' ||
                  session.credentials_configured === true ||
                  session.is_configured === true
                return (
                  <Stack key={session.id} direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                    <Typography variant="body2" fontWeight={500}>
                      {session.name}
                    </Typography>
                    {session.is_default && (
                      <Chip
                        label={t('apiIntegrations.sessions.defaultLabel')}
                        color="secondary"
                        size="small"
                        variant="outlined"
                      />
                    )}
                    {configured ? (
                      <Chip
                        label={t('apiIntegrations.sessions.configured')}
                        color="success"
                        size="small"
                      />
                    ) : (
                      <Chip
                        label={t('apiIntegrations.sessions.notConfigured')}
                        color="warning"
                        size="small"
                      />
                    )}
                    <Typography variant="caption" color="text.secondary">
                      {t(`apiIntegrations.sessions.authTypes.${String(session.auth_type)}`, {
                        defaultValue: String(session.auth_type),
                      })}
                      {session.description ? ` · ${session.description}` : ''}
                    </Typography>
                  </Stack>
                )
              })}
            </Stack>
          )}
        </Box>

        {exposedOperations.length > 0 && missingDescription > 0 && warnings.length === 0 && (
          <Alert severity="warning">
            {t('apiIntegrations.wizard.review.warningMissingDescription', {
              count: missingDescription,
            })}
          </Alert>
        )}
        {sessions.length > 0 &&
          configuredSessions === 0 &&
          unconfiguredSessions > 0 &&
          warnings.length === 0 && (
            <Alert severity="warning">
              {t('apiIntegrations.wizard.review.warningUnconfiguredSession', {
                count: unconfiguredSessions,
              })}
            </Alert>
          )}
      </Stack>
    </Paper>
  )
}

export interface ApiIntegrationWizardProps {
  mode: 'create' | 'edit'
}

export function ApiIntegrationWizard({ mode }: ApiIntegrationWizardProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const params = useParams<{ integrationId: string }>()
  const routeIntegrationId = mode === 'edit' ? params.integrationId : undefined

  const [createdId, setCreatedId] = useState<string | null>(null)
  const activeId = routeIntegrationId ?? createdId
  const isEditMode = mode === 'edit'

  const detailQuery = useApiIntegration(activeId)
  const versionsQuery = useApiIntegrationVersions(activeId)
  const listQuery = useApiIntegrations()
  const sessionsQuery = useApiIntegrationSessions(activeId)

  const createIntegration = useCreateApiIntegration()
  const updateIntegration = useUpdateApiIntegration()
  const updateVersionOperations = useUpdateApiVersionOperations()
  const deactivateIntegration = useDeactivateApiIntegration()
  const importSpec = useImportApiSpec()

  const [step, setStep] = useState(1)
  const [maxStep, setMaxStep] = useState(1)
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugTouched, setSlugTouched] = useState(false)
  const [description, setDescription] = useState('')
  const [showBasicErrors, setShowBasicErrors] = useState(false)
  const [basicServerError, setBasicServerError] = useState<string | null>(null)
  const [specText, setSpecText] = useState('')
  const [specSourceUrl, setSpecSourceUrl] = useState('')
  const [importedResult, setImportedResult] = useState<ApiInitialSpecImportResult | null>(null)
  const [operations, setOperations] = useState<ApiOperation[]>([])
  const [opsDirty, setOpsDirty] = useState(false)
  const [opsError, setOpsError] = useState<string | null>(null)
  const [pageError, setPageError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [activating, setActivating] = useState(false)
  const [activationErrors, setActivationErrors] = useState<string[]>([])

  const hydratedBasicRef = useRef<string | null>(null)
  const hydratedOpsVersionRef = useRef<string | null>(null)

  const detail = detailQuery.data
  const versions = useMemo(() => {
    const source = versionsQuery.data ?? detail?.versions ?? []
    return source.slice().sort((a, b) => a.version_number - b.version_number)
  }, [versionsQuery.data, detail?.versions])

  const activeVersionSummary =
    versions.find((v) => v.status === 'active') ?? detail?.active_version ?? null
  const importedVersionSummary =
    importedResult?.version ?? importedResult?.created_version ?? null
  const editableVersionSummary =
    findEditableVersion(versions, activeVersionSummary) ??
    detail?.editable_version ??
    (importedVersionSummary?.id ? importedVersionSummary : null)
  const versionDetailQuery = useApiIntegrationVersion(
    activeId,
    editableVersionSummary?.id ?? null,
  )
  const versionDetail = versionDetailQuery.data

  // Hydrate basic info once when opening an existing integration.
  useEffect(() => {
    if (!isEditMode || !detail) return
    if (hydratedBasicRef.current === detail.id) return
    hydratedBasicRef.current = detail.id
    setName(detail.name)
    setSlug(detail.slug)
    setSlugTouched(true)
    setDescription(detail.description ?? '')
    setMaxStep(5)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isEditMode, detail?.id])

  const opsVersionId = editableVersionSummary?.id ?? null
  const detailCatalogue = detail?.catalogue ?? detail?.operations
  const versionOpsSource = useMemo(() => {
    if (versionDetail && versionDetail.id === opsVersionId) return versionDetail.operations
    if (
      detailCatalogue &&
      opsVersionId &&
      (detail?.catalogue_version_id === opsVersionId ||
        detail?.active_version_id === opsVersionId ||
        detail?.active_version?.id === opsVersionId ||
        detail?.editable_version?.id === opsVersionId)
    ) {
      return detailCatalogue
    }
    return null
  }, [
    versionDetail,
    opsVersionId,
    detailCatalogue,
    detail?.catalogue_version_id,
    detail?.active_version_id,
    detail?.active_version?.id,
    detail?.editable_version?.id,
  ])

  const versionOpsKey = useMemo(
    () =>
      (versionOpsSource ?? [])
        .map(
          (op) =>
            `${op.operation_key}:${op.is_selected ? 1 : 0}:${op.curated_description ?? ''}`,
        )
        .join('|'),
    [versionOpsSource],
  )

  // Hydrate the editable version's persisted catalogue without clobbering in-flight edits.
  useEffect(() => {
    if (versionOpsSource && opsVersionId) {
      if (hydratedOpsVersionRef.current !== opsVersionId) {
        hydratedOpsVersionRef.current = opsVersionId
        setOperations(normalizeOperationList(versionOpsSource))
        setOpsDirty(false)
        return
      }
      if (!opsDirty) {
        setOperations(normalizeOperationList(versionOpsSource))
      }
      return
    }
    const importedOps = importedResult?.catalogue ?? importedResult?.operations
    if (!versionOpsSource && importedOps && !opsVersionId) {
      if (hydratedOpsVersionRef.current !== 'imported') {
        hydratedOpsVersionRef.current = 'imported'
        setOperations(normalizeOperationList(importedOps))
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opsVersionId, versionOpsKey, opsDirty, importedResult])

  const displayVersion: ApiIntegrationVersionSummary | null =
    editableVersionSummary ??
    importedResult?.version ??
    importedResult?.created_version ??
    (importedResult
      ? {
          id: '',
          version_number: 1,
          status: 'draft',
          spec_title: importedResult.spec_title ?? null,
          spec_version: importedResult.spec_version ?? null,
          base_url: importedResult.base_url ?? null,
          catalogue_count:
            importedResult.catalogue_count ??
            importedResult.catalogue?.length ??
            importedResult.operations?.length ??
            0,
          exposed_count: importedResult.exposed_count ?? 0,
        }
      : null)

  const hasVersion = displayVersion != null || operations.length > 0
  const isActiveIntegration = detail?.status === 'active'
  const isActiveEdit = isEditMode && isActiveIntegration
  const isExistingNonDraft = isEditMode && detail != null && detail.status !== 'draft'

  const basicErrors = useMemo(() => {
    const result: { name: string | null; slug: string | null } = { name: null, slug: null }
    if (!name.trim()) result.name = t('apiIntegrations.wizard.basicInfo.nameRequired')
    const trimmedSlug = slug.trim()
    if (!trimmedSlug) result.slug = t('apiIntegrations.wizard.basicInfo.slugRequired')
    else if (!SLUG_PATTERN.test(trimmedSlug)) {
      result.slug = t('apiIntegrations.wizard.basicInfo.slugInvalid')
    } else if (RESERVED_SLUGS.includes(trimmedSlug)) {
      result.slug = t('apiIntegrations.wizard.basicInfo.slugReserved')
    } else if (
      (listQuery.data ?? []).some(
        (item) => item.slug === trimmedSlug && item.id !== activeId,
      )
    ) {
      result.slug = t('apiIntegrations.wizard.basicInfo.slugDuplicate')
    }
    return result
  }, [name, slug, listQuery.data, activeId, t])

  const nameError = showBasicErrors ? basicErrors.name : null
  const slugError = showBasicErrors || slug.trim() ? basicErrors.slug : null

  const isStepReachable = (target: number): boolean => {
    if (target === 1) return true
    if (target === 2) return isEditMode || activeId != null || maxStep >= 2
    if (!hasVersion) return false
    if (isEditMode) return true
    return maxStep >= target
  }

  const persistBasic = async (): Promise<string | null> => {
    setShowBasicErrors(true)
    const errors = basicErrors
    if (errors.name || errors.slug) return null
    setBasicServerError(null)
    try {
      if (!activeId) {
        const created = await createIntegration.mutateAsync({
          name: name.trim(),
          slug: slug.trim(),
          description: description.trim() || null,
        })
        setCreatedId(created.id)
        return created.id
      }
      await updateIntegration.mutateAsync({
        integrationId: activeId,
        payload: {
          name: name.trim(),
          description: description.trim() || null,
          ...(!isActiveIntegration && slug.trim() !== detail?.slug ? { slug: slug.trim() } : {}),
        },
      })
      return activeId
    } catch (err) {
      setBasicServerError(
        extractErrorText(err, t('apiIntegrations.wizard.basicInfo.saveError')),
      )
      return null
    }
  }

  const persistOperations = async (): Promise<boolean> => {
    if (!activeId || !editableVersionSummary || operations.length === 0) {
      return true
    }
    try {
      setOpsError(null)
      await updateVersionOperations.mutateAsync({
        integrationId: activeId,
        versionId: editableVersionSummary.id,
        operations: operations.map((op) => ({
          operation_key: op.operation_key,
          operation_id: op.operation_id ?? null,
          is_selected: op.is_selected,
          curated_description: (op.curated_description ?? '').trim() || null,
        })),
      })
      setOpsDirty(false)
      return true
    } catch (err) {
      setOpsError(extractErrorText(err, t('app.error')))
      return false
    }
  }

  const handleOperationsChange = useCallback((next: ApiOperation[]) => {
    setOperations(next)
    setOpsDirty(true)
    setOpsError(null)
  }, [])

  const handleNext = async () => {
    setPageError(null)
    if (step === 1) {
      const id = await persistBasic()
      if (!id) return
      setStep(2)
      setMaxStep((prev) => Math.max(prev, 2))
      return
    }
    if (step === 2) {
      if (!hasVersion) {
        setPageError(t('apiIntegrations.wizard.specImport.importRequired'))
        return
      }
      setStep(3)
      setMaxStep((prev) => Math.max(prev, 3))
      return
    }
    if (step === 3) {
      if (countExposedOperations(operations) === 0) {
        setOpsError(t('apiIntegrations.wizard.operations.errorSelectAtLeast'))
        return
      }
      const ok = await persistOperations()
      if (!ok) return
      setStep(4)
      setMaxStep((prev) => Math.max(prev, 4))
      return
    }
    if (step === 4) {
      setStep(5)
      setMaxStep((prev) => Math.max(prev, 5))
    }
  }

  const handleSaveDraft = async () => {
    setPageError(null)
    setActivationErrors([])
    const id = await persistBasic()
    if (!id) {
      setStep(1)
      return
    }
    if (editableVersionSummary && opsDirty) {
      const ok = await persistOperations()
      if (!ok) return
    }
    navigate('/api-integrations')
  }

  const handleSaveActive = async () => {
    setPageError(null)
    setActivationErrors([])
    const id = await persistBasic()
    if (!id) {
      setStep(1)
      return
    }
    if (editableVersionSummary) {
      const ok = await persistOperations()
      if (!ok) return
    }
    navigate('/api-integrations')
  }

  const handleActivateClick = async () => {
    setPageError(null)
    setActivationErrors([])
    setShowBasicErrors(true)
    if (basicErrors.name || basicErrors.slug) {
      setStep(1)
      return
    }
    if (countExposedOperations(operations) === 0) {
      setActivationErrors([t('apiIntegrations.wizard.operations.errorSelectAtLeast')])
      setStep(3)
      setOpsError(t('apiIntegrations.wizard.operations.errorSelectAtLeast'))
      return
    }
    const id = await persistBasic()
    if (!id) {
      setStep(1)
      return
    }
    if (editableVersionSummary && (opsDirty || operations.length > 0)) {
      const ok = await persistOperations()
      if (!ok) return
    }
    if (!displayVersion) {
      setActivationErrors([t('apiIntegrations.wizard.review.noVersionHint')])
      return
    }
    setActivating(true)
  }

  const handleDeactivate = async () => {
    if (!activeId) return
    try {
      setPageError(null)
      await deactivateIntegration.mutateAsync({ integrationId: activeId })
      setNotice(t('apiIntegrations.wizard.review.deactivatedNotice'))
    } catch (err) {
      setPageError(extractErrorText(err, t('app.error')))
    }
  }

  const handleImportSuccess = (result: ApiInitialSpecImportResult) => {
    setImportedResult(result)
    const importedVersion = result.version ?? result.created_version
    if (importedVersion?.source_url && !specSourceUrl) {
      setSpecSourceUrl(importedVersion.source_url)
    }
    setMaxStep((prev) => Math.max(prev, 3))
    const importedOps = result.catalogue ?? result.operations
    if (importedOps && !editableVersionSummary) {
      setOperations(normalizeOperationList(importedOps))
      hydratedOpsVersionRef.current = 'imported'
    }
  }

  const reviewWarnings: string[] = []
  const exposedOperations = operations.filter((op) => op.is_selected)
  const missingDescriptionCount = exposedOperations.filter(
    (op) => !operationEffectiveDescription(op),
  ).length
  if (exposedOperations.length === 0 && hasVersion) {
    reviewWarnings.push(t('apiIntegrations.wizard.review.warningNoExposed'))
  }
  if (missingDescriptionCount > 0) {
    reviewWarnings.push(
      t('apiIntegrations.wizard.review.warningMissingDescription', {
        count: missingDescriptionCount,
      }),
    )
  }
  const sessions = sessionsQuery.data ?? []
  const unconfiguredCount = sessions.filter(
    (s) =>
      s.auth_type !== 'none' &&
      s.credentials_configured !== true &&
      s.is_configured !== true,
  ).length
  if (sessions.length === 0) {
    reviewWarnings.push(t('apiIntegrations.wizard.review.warningNoSessions'))
  } else if (unconfiguredCount > 0) {
    reviewWarnings.push(
      t('apiIntegrations.wizard.review.warningUnconfiguredSession', {
        count: unconfiguredCount,
      }),
    )
  }

  const activationVersion: ApiIntegrationVersionSummary | null = displayVersion
    ? {
        ...displayVersion,
        operations,
        exposed_count: countExposedOperations(operations),
        catalogue_count: operations.length || versionTotalCount(displayVersion),
      }
    : null
  const queryError = detailQuery.error ?? versionsQuery.error
  const loadingEdit = isEditMode && detailQuery.isLoading && !detail

  if (loadingEdit) {
    return (
      <Box>
        <CircularProgress />
      </Box>
    )
  }

  return (
    <Box sx={{ pb: 14 }}>
      <Button size="small" onClick={() => navigate('/api-integrations')} sx={{ mb: 1 }}>
        ← {t('apiIntegrations.upgrade.backToList')}
      </Button>
      <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2} mb={2}>
        <Box>
          <Box display="flex" alignItems="center" gap={0.5}>
            <Typography variant="h4" fontWeight={700}>
              {isEditMode
                ? t('apiIntegrations.wizard.titleEdit')
                : t('apiIntegrations.wizard.titleCreate')}
            </Typography>
            <HelpPopover
              ariaLabel={t('apiIntegrations.wizard.help.open')}
              title={t('apiIntegrations.wizard.help.title')}
              testId="wizard-header-help"
            >
              <p>
                {isEditMode
                  ? t('apiIntegrations.wizard.subtitleEdit', {
                      name: name || detail?.name || '',
                      slug: slug || detail?.slug || '',
                    })
                  : t('apiIntegrations.wizard.subtitleCreate')}
              </p>
            </HelpPopover>
          </Box>
        </Box>
        {isEditMode && detail && (
          <Chip
            label={versionStatusLabel(t, detail.status)}
            color={integrationStatusColor(detail.status)}
            size="small"
          />
        )}
      </Box>

      {queryError != null && (
        <PermissionDeniedAlert error={queryError} fallbackMessage={t('app.error')} />
      )}
      {pageError && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setPageError(null)}>
          {pageError}
        </Alert>
      )}
      {basicServerError && step !== 1 && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setBasicServerError(null)}>
          {basicServerError}
        </Alert>
      )}
      {notice && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setNotice(null)}>
          {notice}
        </Alert>
      )}

      <WizardStepper
        currentStep={step}
        isReachable={isStepReachable}
        onSelect={(target) => {
          if (isStepReachable(target)) setStep(target)
        }}
      />

      {step === 1 && (
        <BasicInfoStep
          name={name}
          slug={slug}
          description={description}
          nameError={nameError}
          slugError={slugError}
          serverError={basicServerError}
          slugDisabled={isEditMode && isActiveIntegration}
          onNameChange={(value) => {
            setName(value)
            setBasicServerError(null)
            if (!slugTouched) setSlug(slugify(value))
          }}
          onSlugChange={(value) => {
            setSlug(value)
            setSlugTouched(true)
            setBasicServerError(null)
          }}
          onDescriptionChange={(value) => {
            setDescription(value)
            setBasicServerError(null)
          }}
        />
      )}

      {step === 2 && (
        <SpecImportStep
          mode={mode}
          integrationId={activeId ?? null}
          version={displayVersion}
          hasVersion={hasVersion}
          specText={specText}
          onSpecTextChange={setSpecText}
          sourceUrl={specSourceUrl}
          onSourceUrlChange={setSpecSourceUrl}
          importedResult={importedResult}
          onImported={handleImportSuccess}
          onOpenUpgrade={() => {
            if (activeId) navigate(`/api-integrations/${activeId}/upgrade`)
          }}
        />
      )}

      {step === 3 && (
        <OperationsCurationStep
          operations={operations}
          onChange={handleOperationsChange}
          error={opsError}
          versionStatus={editableVersionSummary?.status}
          versionNumber={editableVersionSummary?.version_number ?? displayVersion?.version_number ?? 1}
          hasVersion={hasVersion}
        />
      )}

      {step === 4 && (
        <Paper variant="outlined" sx={{ p: 2.5 }}>
          {activeId ? (
            <ApiSessionsPanel
              integrationId={activeId}
              integrationName={name || detail?.name}
              integrationSlug={slug || detail?.slug}
            />
          ) : (
            <Alert severity="info">{t('apiIntegrations.wizard.basicInfo.saveError')}</Alert>
          )}
        </Paper>
      )}

      {step === 5 && (
        <ReviewFinishStep
          name={name}
          slug={slug}
          description={description}
          specTitle={
            displayVersion?.spec_title ??
            importedResult?.spec_title ??
            detail?.active_version?.spec_title ??
            null
          }
          specVersion={
            displayVersion?.spec_version ??
            importedResult?.spec_version ??
            detail?.active_version?.spec_version ??
            null
          }
          baseUrl={
            displayVersion?.base_url ??
            importedResult?.base_url ??
            detail?.active_version?.base_url ??
            null
          }
          catalogueCount={
            operations.length || (displayVersion ? versionTotalCount(displayVersion) : 0)
          }
          exposedOperations={exposedOperations}
          sessions={sessions}
          isActiveEdit={isActiveEdit}
          versionNumber={editableVersionSummary?.version_number ?? displayVersion?.version_number ?? null}
          warnings={reviewWarnings}
          activationErrors={activationErrors}
          onGoToSessions={() => setStep(4)}
          onGoToBasicInfo={() => setStep(1)}
        />
      )}

      <Box display="flex" justifyContent="space-between" alignItems="center" mt={3} gap={2} flexWrap="wrap">
        <Box display="flex" gap={1} alignItems="center" flexWrap="wrap">
          {step < 5 && (
            <Button onClick={() => navigate('/api-integrations')}>
              {t('apiIntegrations.wizard.cancel')}
            </Button>
          )}
          {step === 5 && !isExistingNonDraft && (
            <Button variant="outlined" onClick={() => void handleSaveDraft()}>
              {t('apiIntegrations.wizard.saveDraft')}
            </Button>
          )}
          {step === 5 && isExistingNonDraft && (
            <>
              <Button onClick={() => navigate('/api-integrations')}>
                {t('apiIntegrations.wizard.cancel')}
              </Button>
              {isActiveEdit && (
                <Button
                  variant="outlined"
                  color="warning"
                  startIcon={<PowerSettingsNewIcon />}
                  onClick={() => void handleDeactivate()}
                  disabled={deactivateIntegration.isPending}
                >
                  {t('apiIntegrations.wizard.deactivateIntegration')}
                </Button>
              )}
            </>
          )}
        </Box>
        <Box display="flex" gap={1} alignItems="center">
          {step > 1 && (
            <Button onClick={() => setStep((s) => Math.max(1, s - 1))}>
              {t('apiIntegrations.wizard.back')}
            </Button>
          )}
          {step < 5 && (
            <Button
              variant="contained"
              onClick={() => void handleNext()}
              disabled={
                createIntegration.isPending ||
                updateIntegration.isPending ||
                updateVersionOperations.isPending ||
                importSpec.isPending
              }
            >
              {t('apiIntegrations.wizard.next')}
            </Button>
          )}
          {step === 5 && isExistingNonDraft && (
            <Button
              variant={isActiveEdit ? 'contained' : 'outlined'}
              onClick={() => void handleSaveActive()}
            >
              {t('apiIntegrations.wizard.saveChanges')}
            </Button>
          )}
          {step === 5 && !isActiveEdit && (
            <Button
              variant="contained"
              startIcon={<CheckIcon />}
              onClick={() => void handleActivateClick()}
              disabled={createIntegration.isPending || updateIntegration.isPending}
            >
              {t('apiIntegrations.wizard.activateIntegration')}
            </Button>
          )}
        </Box>
      </Box>

      <VersionActivationDialog
        open={activating && activationVersion != null}
        integrationId={activeId ?? ''}
        integrationName={name || detail?.name || ''}
        version={activationVersion}
        origin="integration"
        onClose={() => setActivating(false)}
        onActivated={() => {
          setActivating(false)
          navigate('/api-integrations')
        }}
        onActivationError={(err) => {
          setActivationErrors(
            extractErrorMessages(
              err,
              t('apiIntegrations.wizard.review.activateErrorsTitle'),
            ),
          )
        }}
      />
    </Box>
  )
}

export default ApiIntegrationWizard
