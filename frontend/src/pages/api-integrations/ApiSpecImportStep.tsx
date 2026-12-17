import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material'
import UploadFileIcon from '@mui/icons-material/UploadFile'
import LinkIcon from '@mui/icons-material/Link'
import { HelpPopover } from '../../components/common/HelpPopover'
import {
  useFetchSpecFromUrl,
  useImportApiSpec,
} from '../../hooks/useApiIntegrations'
import type {
  ApiInitialSpecImportResult,
  ApiIntegrationVersionSummary,
} from '../../types'
import {
  extractErrorMessages,
  formatStructuredMessages,
  versionExposedCount,
  versionStatusColor,
  versionStatusLabel,
  versionTotalCount,
} from './apiIntegrationUtils'

export interface SpecImportStepProps {
  mode: 'create' | 'edit'
  integrationId: string | null
  version: ApiIntegrationVersionSummary | null
  hasVersion: boolean
  specText: string
  onSpecTextChange: (text: string) => void
  sourceUrl: string
  onSourceUrlChange: (value: string) => void
  importedResult: ApiInitialSpecImportResult | null
  onImported: (result: ApiInitialSpecImportResult) => void
  onOpenUpgrade: () => void
}

/** Wizard step 2: initial OpenAPI import (creates version 1) or read-only snapshot. */
export function SpecImportStep({
  mode,
  integrationId,
  version,
  hasVersion,
  specText,
  onSpecTextChange,
  sourceUrl,
  onSourceUrlChange,
  importedResult,
  onImported,
  onOpenUpgrade,
}: SpecImportStepProps) {
  const { t } = useTranslation()
  const importSpec = useImportApiSpec()
  const fetchSpec = useFetchSpecFromUrl()
  const [errors, setErrors] = useState<string[]>([])
  const [uploadedName, setUploadedName] = useState<string | null>(null)

  const readOnlySnapshot = hasVersion && !!version && (mode === 'edit' || importedResult != null)

  const handleImport = async () => {
    if (!integrationId || (!specText.trim() && !sourceUrl.trim())) return
    try {
      setErrors([])
      const result = await importSpec.mutateAsync({
        integrationId,
        content: specText,
        sourceUrl: sourceUrl.trim() || undefined,
      })
      onImported(result)
    } catch (err) {
      setErrors(
        extractErrorMessages(err, t('apiIntegrations.wizard.specImport.failedTitle')),
      )
    }
  }

  const handleFetchFromUrl = async () => {
    const url = sourceUrl.trim()
    if (!url) return
    try {
      setErrors([])
      const fetched = await fetchSpec.mutateAsync({ url })
      onSpecTextChange(fetched.content)
      onSourceUrlChange(fetched.source_url)
      setUploadedName(null)
    } catch (err) {
      setErrors(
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
      setErrors([])
    }
    reader.onerror = () => {
      setErrors([t('app.error')])
    }
    reader.readAsText(file)
  }

  if (readOnlySnapshot && version) {
    const warnings = formatStructuredMessages(
      version.warnings ?? importedResult?.warnings ?? [],
    )
    const total = versionTotalCount(version)
    const exposed = versionExposedCount(version)
    return (
      <Paper variant="outlined" sx={{ p: 2.5 }}>
        <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2} mb={2}>
          <Box>
            <Box display="flex" alignItems="center" gap={0.5}>
              <Typography variant="h6">
                {t('apiIntegrations.wizard.specImport.existing.title')}
              </Typography>
              <HelpPopover
                ariaLabel={t('apiIntegrations.wizard.specImport.help.open')}
                title={t('apiIntegrations.wizard.specImport.help.title')}
                testId="spec-import-snapshot-help"
              >
                <p>{t('apiIntegrations.wizard.specImport.existing.subtitle')}</p>
                <p>{t('apiIntegrations.wizard.specImport.existing.infoNote')}</p>
              </HelpPopover>
            </Box>
          </Box>
          {mode === 'edit' && (
            <Button
              variant="contained"
              size="small"
              startIcon={<UploadFileIcon />}
              onClick={onOpenUpgrade}
            >
              {t('apiIntegrations.wizard.specImport.existing.upgradeCta')}
            </Button>
          )}
        </Box>

        {mode === 'create' && importedResult && (
          <Alert severity="success" sx={{ mb: 2 }}>
            {t('apiIntegrations.wizard.specImport.successTitle')}
          </Alert>
        )}

        <Box display="flex" alignItems="center" gap={1} mb={2} flexWrap="wrap">
          <Chip
            label={t('apiIntegrations.wizard.specImport.existing.versionLabel', {
              number: version.version_number,
            })}
            size="small"
            variant="outlined"
          />
          <Chip
            label={versionStatusLabel(t, version.status)}
            color={versionStatusColor(version.status)}
            size="small"
          />
          <Typography variant="body2" color="text.secondary">
            {t('apiIntegrations.wizard.specImport.existing.openApiSpec')}
          </Typography>
        </Box>

        <Box
          display="grid"
          gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }}
          gap={1.5}
          mb={2}
        >
          <Box>
            <Typography variant="caption" color="text.secondary" display="block">
              {t('apiIntegrations.wizard.specImport.metadata.title')}
            </Typography>
            <Typography variant="body2">{version.spec_title ?? '—'}</Typography>
          </Box>
          <Box>
            <Typography variant="caption" color="text.secondary" display="block">
              {t('apiIntegrations.wizard.specImport.metadata.version')}
            </Typography>
            <Typography variant="body2">{version.spec_version ?? '—'}</Typography>
          </Box>
          <Box>
            <Typography variant="caption" color="text.secondary" display="block">
              {t('apiIntegrations.wizard.specImport.metadata.baseUrl')}
            </Typography>
            <Typography variant="body2" component="code" sx={{ wordBreak: 'break-all' }}>
              {version.base_url ?? '—'}
            </Typography>
          </Box>
          <Box>
            <Typography variant="caption" color="text.secondary" display="block">
              {t('apiIntegrations.wizard.specImport.metadata.operations')}
            </Typography>
            <Typography variant="body2">
              {t('apiIntegrations.wizard.specImport.operationsFound', {
                count: total,
              })}
              {exposed > 0
                ? ` · ${t('apiIntegrations.wizard.specImport.exposedCount', { count: exposed })}`
                : ''}
            </Typography>
          </Box>
          {(version.source_url || sourceUrl) && (
            <Box sx={{ gridColumn: { xs: '1', sm: '1 / -1' } }}>
              <Typography variant="caption" color="text.secondary" display="block">
                {t('apiIntegrations.specSource.savedLabel')}
              </Typography>
              <Typography variant="body2" component="code" sx={{ wordBreak: 'break-all' }}>
                {version.source_url ?? sourceUrl}
              </Typography>
            </Box>
          )}
        </Box>

        {warnings.length > 0 && (
          <Alert severity="warning" sx={{ mb: 2 }}>
            <Typography variant="subtitle2">
              {t('apiIntegrations.wizard.specImport.warningsTitle')}
            </Typography>
            {warnings.map((warning) => (
              <Typography key={warning} variant="body2">
                {warning}
              </Typography>
            ))}
          </Alert>
        )}

      </Paper>
    )
  }

  const importing = importSpec.isPending

  return (
    <Paper variant="outlined" sx={{ p: 2.5 }}>
      <Box display="flex" alignItems="center" gap={0.5} mb={2}>
        <Typography variant="h6">{t('apiIntegrations.wizard.specImport.title')}</Typography>
        <HelpPopover
          ariaLabel={t('apiIntegrations.wizard.specImport.help.open')}
          title={t('apiIntegrations.wizard.specImport.help.title')}
          testId="spec-import-help"
        >
          <p>{t('apiIntegrations.wizard.specImport.subtitle')}</p>
          <p>{t('apiIntegrations.specSource.urlHint')}</p>
          <p>{t('apiIntegrations.specSource.savedUrlHint', { number: 1 })}</p>
          <p>{t('apiIntegrations.wizard.specImport.hint')}</p>
        </HelpPopover>
      </Box>

      {errors.length > 0 && (
        <Alert severity="error" sx={{ mb: 2 }}>
          <Typography variant="subtitle2">
            {t('apiIntegrations.wizard.specImport.failedTitle')}
          </Typography>
          {errors.map((message, idx) => (
            <Typography key={`${message}-${idx}`} variant="body2">
              {message}
            </Typography>
          ))}
        </Alert>
      )}

      {importedResult?.warnings && importedResult.warnings.length > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          <Typography variant="subtitle2">
            {t('apiIntegrations.wizard.specImport.warningsTitle')}
          </Typography>
          {formatStructuredMessages(importedResult.warnings).map((warning, idx) => (
            <Typography key={`${warning}-${idx}`} variant="body2">
              {warning}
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
              if (errors.length > 0) setErrors([])
            }}
            placeholder={t('apiIntegrations.specSource.urlPlaceholder')}
            size="small"
            fullWidth
          />
          <Button
            variant="outlined"
            size="small"
            startIcon={<LinkIcon />}
            onClick={() => void handleFetchFromUrl()}
            disabled={!sourceUrl.trim() || fetchSpec.isPending || importing}
            sx={{ mt: 0.25, flexShrink: 0 }}
          >
            {fetchSpec.isPending
              ? t('apiIntegrations.specSource.loadingFromUrl')
              : t('apiIntegrations.specSource.loadFromUrl')}
          </Button>
        </Box>
        <TextField
          label={t('apiIntegrations.wizard.specImport.documentLabel')}
          value={specText}
          onChange={(event) => {
            onSpecTextChange(event.target.value)
            if (errors.length > 0) setErrors([])
          }}
          placeholder={t('apiIntegrations.wizard.specImport.placeholder')}
          multiline
          minRows={10}
          fullWidth
          slotProps={{ input: { sx: { fontFamily: 'monospace', fontSize: '0.8rem' } } }}
        />
        <Box display="flex" alignItems="center" gap={1.5} flexWrap="wrap">
          <Button variant="outlined" size="small" component="label" startIcon={<UploadFileIcon />}>
            {t('apiIntegrations.wizard.specImport.upload')}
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
              {t('apiIntegrations.wizard.specImport.uploadLoaded', { name: uploadedName })}
            </Typography>
          )}
          <Button
            variant="contained"
            size="small"
            onClick={() => void handleImport()}
            disabled={!integrationId || (!specText.trim() && !sourceUrl.trim()) || importing || fetchSpec.isPending}
          >
            {importing
              ? t('apiIntegrations.wizard.specImport.importing')
              : t('apiIntegrations.wizard.specImport.import')}
          </Button>
        </Box>
      </Stack>
    </Paper>
  )
}

export default SpecImportStep
