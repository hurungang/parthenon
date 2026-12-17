import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  InputAdornment,
  Paper,
  Stack,
  Switch,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material'
import SearchIcon from '@mui/icons-material/Search'
import { HelpPopover } from '../../components/common/HelpPopover'
import type { ApiOperation } from '../../types'
import {
  countExposedOperations,
  operationApiDescription,
  operationDisplayKey,
  operationEffectiveDescription,
} from './apiIntegrationUtils'

export type OperationExposureFilter = 'all' | 'exposed' | 'not_exposed'

function methodColor(method: string): 'primary' | 'success' | 'warning' | 'error' | 'default' {
  const upper = method.toUpperCase()
  if (upper === 'GET') return 'success'
  if (upper === 'POST') return 'primary'
  if (upper === 'PUT' || upper === 'PATCH') return 'warning'
  if (upper === 'DELETE') return 'error'
  return 'default'
}

export function filterOperations(
  operations: ApiOperation[],
  filter: OperationExposureFilter,
  search: string,
): ApiOperation[] {
  const needle = search.trim().toLowerCase()
  return operations.filter((op) => {
    if (filter === 'exposed' && !op.is_selected) return false
    if (filter === 'not_exposed' && op.is_selected) return false
    if (!needle) return true
    return [
      op.summary ?? '',
      op.path ?? '',
      op.operation_key ?? '',
      op.operation_id ?? '',
      op.method ?? '',
      op.tool_name ?? '',
      op.curated_description ?? '',
      op.api_description ?? '',
      operationEffectiveDescription(op),
    ]
      .join(' ')
      .toLowerCase()
      .includes(needle)
  })
}

export interface OperationSchemaPreviewProps {
  operation: ApiOperation
}

/** Read-only schema viewer for an operation (input schema + optional response view). */
export function OperationSchemaPreview({ operation }: OperationSchemaPreviewProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const inputSchema = operation.input_schema ?? {}
  const responseSchema = operation.response_schema ?? null

  return (
    <Box>
      <Button size="small" onClick={() => setOpen((v) => !v)}>
        {t('apiIntegrations.wizard.operations.viewSchema')}
      </Button>
      {open && (
        <Box sx={{ mt: 1 }}>
          <Typography variant="caption" color="text.secondary" fontWeight={600}>
            {t('apiIntegrations.wizard.operations.inputSchema')}
          </Typography>
          <Box
            component="pre"
            sx={{
              m: 0,
              mt: 0.5,
              p: 1,
              bgcolor: 'action.hover',
              borderRadius: 1,
              fontSize: '0.75rem',
              fontFamily: 'monospace',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              maxHeight: 220,
              overflow: 'auto',
            }}
          >
            {JSON.stringify(inputSchema, null, 2)}
          </Box>
          {responseSchema && (
            <>
              <Typography
                variant="caption"
                color="text.secondary"
                fontWeight={600}
                display="block"
                sx={{ mt: 1 }}
              >
                {t('apiIntegrations.wizard.operations.responseSchema')}
              </Typography>
              <Box
                component="pre"
                sx={{
                  m: 0,
                  mt: 0.5,
                  p: 1,
                  bgcolor: 'action.hover',
                  borderRadius: 1,
                  fontSize: '0.75rem',
                  fontFamily: 'monospace',
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-word',
                  maxHeight: 220,
                  overflow: 'auto',
                }}
              >
                {JSON.stringify(responseSchema, null, 2)}
              </Box>
            </>
          )}
        </Box>
      )}
    </Box>
  )
}

export interface OperationCurationToolbarProps {
  filter: OperationExposureFilter
  onFilterChange: (filter: OperationExposureFilter) => void
  counts: { all: number; exposed: number; notExposed: number }
  search: string
  onSearchChange: (value: string) => void
  onExposeAllShown?: () => void
  onHideAllShown?: () => void
  editable?: boolean
}

/** Shared All/Exposed/Not exposed filter + search toolbar for operation curation. */
export function OperationCurationToolbar({
  filter,
  onFilterChange,
  counts,
  search,
  onSearchChange,
  onExposeAllShown,
  onHideAllShown,
  editable = true,
}: OperationCurationToolbarProps) {
  const { t } = useTranslation()
  return (
    <Stack
      direction={{ xs: 'column', lg: 'row' }}
      spacing={1}
      alignItems={{ lg: 'center' }}
      flexWrap="wrap"
      useFlexGap
      mb={1.5}
    >
      <ToggleButtonGroup
        size="small"
        exclusive
        value={filter}
        onChange={(_event, value: OperationExposureFilter | null) => {
          if (value) onFilterChange(value)
        }}
      >
        <ToggleButton value="all">
          {t('apiIntegrations.wizard.operations.filterAll')} ({counts.all})
        </ToggleButton>
        <ToggleButton value="exposed">
          {t('apiIntegrations.wizard.operations.filterExposed')} ({counts.exposed})
        </ToggleButton>
        <ToggleButton value="not_exposed">
          {t('apiIntegrations.wizard.operations.filterNotExposed')} ({counts.notExposed})
        </ToggleButton>
      </ToggleButtonGroup>
      <TextField
        size="small"
        value={search}
        onChange={(event) => onSearchChange(event.target.value)}
        placeholder={t('apiIntegrations.wizard.operations.searchPlaceholder')}
        sx={{ flex: 1, minWidth: 240 }}
        InputProps={{
          startAdornment: (
            <InputAdornment position="start">
              <SearchIcon fontSize="small" />
            </InputAdornment>
          ),
        }}
      />
      {editable && onExposeAllShown && (
        <Button size="small" onClick={onExposeAllShown}>
          {t('apiIntegrations.wizard.operations.exposeAllShown')}
        </Button>
      )}
      {editable && onHideAllShown && (
        <Button size="small" onClick={onHideAllShown}>
          {t('apiIntegrations.wizard.operations.hideAllShown')}
        </Button>
      )}
    </Stack>
  )
}

export interface OperationCurationRowProps {
  operation: ApiOperation
  editable?: boolean
  onToggle: (operation: ApiOperation) => void
  onDescriptionChange: (operation: ApiOperation, value: string) => void
  added?: boolean
  descriptionLabel?: string
}

/** Full-catalogue operation row with exposure switch, description editor and schema view. */
export const OperationCurationRow = memo(function OperationCurationRow({
  operation,
  editable = true,
  onToggle,
  onDescriptionChange,
  added = false,
  descriptionLabel,
}: OperationCurationRowProps) {
  const { t } = useTranslation()
  const apiDesc = operationApiDescription(operation)
  const propDescription = operation.curated_description ?? ''
  const [descriptionDraft, setDescriptionDraft] = useState(propDescription)
  const focusedRef = useRef(false)

  useEffect(() => {
    if (!focusedRef.current) setDescriptionDraft(propDescription)
  }, [propDescription])

  // Typing stays local to this row — the parent catalogue is only updated on
  // blur, so large specifications do not re-render every row per keystroke.
  const trimmedDraft = descriptionDraft.trim()
  const effective = trimmedDraft || apiDesc || null
  const name = operation.summary || operationDisplayKey(operation)
  const helperText = trimmedDraft
    ? t('apiIntegrations.wizard.operations.effectiveDescription', { text: effective })
    : undefined

  const commitDescription = () => {
    focusedRef.current = false
    if (descriptionDraft !== propDescription) {
      onDescriptionChange(operation, descriptionDraft)
    }
  }

  return (
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
        <Switch
          size="small"
          checked={operation.is_selected}
          disabled={!editable}
          onChange={() => onToggle(operation)}
          slotProps={{
            input: {
              'aria-label': t('apiIntegrations.wizard.operations.exposeToggleAria', { name }),
            },
          }}
        />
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
        {added && (
          <Chip
            label={t('apiIntegrations.upgrade.operations.addedChip')}
            color="success"
            size="small"
          />
        )}
        <Chip
          label={
            operation.is_selected
              ? t('apiIntegrations.wizard.operations.exposedChip')
              : t('apiIntegrations.wizard.operations.hiddenChip')
          }
          color={operation.is_selected ? 'success' : 'default'}
          size="small"
        />
        {operation.is_selected && (
          <Typography variant="caption" color="text.secondary" component="code">
            {operation.tool_name}
          </Typography>
        )}
      </Stack>

      <Box sx={{ mt: 1, pl: { xs: 0, sm: 6 } }}>
        {operation.is_selected && (
          <>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.5 }}>
              {t('apiIntegrations.wizard.operations.toolName', { name: operation.tool_name })}
            </Typography>
            <TextField
              label={
                descriptionLabel ?? t('apiIntegrations.wizard.operations.descriptionLabel')
              }
              value={descriptionDraft}
              onChange={(event) => setDescriptionDraft(event.target.value)}
              onFocus={() => {
                focusedRef.current = true
              }}
              onBlur={commitDescription}
              placeholder={
                apiDesc || t('apiIntegrations.wizard.operations.descriptionPlaceholder')
              }
              disabled={!editable}
              multiline
              minRows={2}
              fullWidth
              size="small"
              helperText={helperText}
            />
            {!effective && (
              <Typography variant="caption" color="warning.main" display="block" sx={{ mt: 0.5 }}>
                {t('apiIntegrations.wizard.operations.missingDescriptionShort')}
              </Typography>
            )}
          </>
        )}
        <OperationSchemaPreview operation={operation} />
      </Box>
    </Paper>
  )
})

export interface OperationsCurationStepProps {
  operations: ApiOperation[]
  onChange: (operations: ApiOperation[]) => void
  error?: string | null
  versionStatus?: string
  versionNumber?: number
  hasVersion?: boolean
}

/**
 * Wizard step 3: the full persisted catalogue of the editable version with
 * exposure/description curation (saved in place — never creates a version).
 */
export function OperationsCurationStep({
  operations,
  onChange,
  error,
  versionStatus,
  versionNumber,
  hasVersion = true,
}: OperationsCurationStepProps) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState<OperationExposureFilter>('all')
  const [search, setSearch] = useState('')

  const filtered = useMemo(
    () => filterOperations(operations, filter, search),
    [operations, filter, search],
  )
  const exposed = countExposedOperations(operations)
  const hidden = operations.length - exposed
  const missingDescription = operations.filter(
    (op) => op.is_selected && !operationEffectiveDescription(op),
  ).length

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

  if (!hasVersion) {
    return <Alert severity="info">{t('apiIntegrations.wizard.operations.noVersion')}</Alert>
  }

  return (
    <Box>
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      <OperationCurationToolbar
        filter={filter}
        onFilterChange={setFilter}
        counts={{ all: operations.length, exposed, notExposed: hidden }}
        search={search}
        onSearchChange={setSearch}
        onExposeAllShown={() => bulk(true)}
        onHideAllShown={() => bulk(false)}
      />

      <Box display="flex" alignItems="center" gap={0.5} sx={{ mb: 1.5 }}>
        <Typography variant="body2" color="text.secondary">
          {t('apiIntegrations.wizard.operations.metaExposed', {
            exposed,
            hidden,
            total: operations.length,
          })}
          {missingDescription > 0
            ? ` · ${t('apiIntegrations.wizard.operations.metaMissingDescription', {
                count: missingDescription,
              })}`
            : ''}
        </Typography>
        <HelpPopover
          ariaLabel={t('apiIntegrations.wizard.operations.help.open')}
          title={t('apiIntegrations.wizard.operations.help.title')}
          testId="operations-curation-help"
        >
          <p>
            {versionStatus === 'active'
              ? t('apiIntegrations.wizard.operations.activeNotice')
              : t('apiIntegrations.wizard.operations.draftNotice', {
                  number: versionNumber ?? '—',
                })}
          </p>
          <p>{t('apiIntegrations.wizard.operations.descFromSpec')}</p>
          <p>{t('apiIntegrations.wizard.operations.descMissing')}</p>
        </HelpPopover>
      </Box>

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
              onToggle={toggle}
              onDescriptionChange={changeDescription}
            />
          ))}
        </Stack>
      )}

      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1.5 }}>
        {filtered.length !== operations.length
          ? t('apiIntegrations.wizard.operations.shownByFilter', {
              filtered: filtered.length,
              total: operations.length,
            })
          : t('apiIntegrations.wizard.operations.allShown', { total: operations.length })}
      </Typography>

    </Box>
  )
}

export default OperationsCurationStep
