import { useMemo } from 'react'
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Box,
  Chip,
  Typography,
} from '@mui/material'
import ExpandMoreIcon from '@mui/icons-material/ExpandMore'
import { useTranslation } from 'react-i18next'
import { useDataTypes } from '../../hooks/useDataTypes'
import { contractPreviewRows, type ContractPreviewRow } from '../../utils/dataTypeContract'
import type { AgentDataType } from '../../types'

interface ContractSchemaPreviewProps {
  /** The selected contract data type (null → no preview). */
  dataType: AgentDataType | null
  /** Which boundary the preview describes (input / output). */
  kind: 'input' | 'output'
  /**
   * Pre-resolved registry entries used to expand child fields one level.
   * When omitted the component reads the registry list itself so previews
   * update immediately when the selection changes.
   */
  registry?: AgentDataType[]
  defaultExpanded?: boolean
  /**
   * `accordion` (default) renders the collapsed-by-default inline block;
   * `dialog` renders only the rows table + registry hint (for use inside a
   * preview dialog opened from an icon next to the type select).
   */
  variant?: 'accordion' | 'dialog'
}

/**
 * Read-only preview of the selected contract data type (task 5.10): field
 * names, descriptions, types, allowed values, required/list markers and
 * child fields expanded ONE level. No editing path and no navigation — a hint
 * points at the registry for changes.
 */
export function ContractSchemaPreview({
  dataType,
  kind,
  registry,
  defaultExpanded = false,
  variant = 'accordion',
}: ContractSchemaPreviewProps) {
  const { t } = useTranslation()
  const { data: listResponse } = useDataTypes({ page: 1, page_size: 100 })

  const allTypes = useMemo<AgentDataType[]>(
    () => registry ?? listResponse?.items ?? [],
    [registry, listResponse],
  )

  const rows = useMemo<ContractPreviewRow[]>(
    () => (dataType ? contractPreviewRows(dataType.fields, new Map(allTypes.map((dt) => [dt.id, dt]))) : []),
    [dataType, allTypes],
  )

  if (!dataType) return null

  const rowsTable = (
    <>
      {rows.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          {t('agents.types.contract.previewNoFields', { defaultValue: 'This data type defines no fields.' })}
        </Typography>
      ) : (
        <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
          <Box component="thead">
            <Box component="tr">
              {[
                { h: t('agents.types.contract.fieldName'), width: '25%' },
                { h: t('agents.types.contract.fieldType'), width: '20%' },
                { h: t('agents.types.contract.fieldValues'), width: '55%' },
              ].map(({ h, width }) => (
                <Box
                  key={h}
                  component="th"
                  sx={{
                    textAlign: 'left',
                    p: 0.5,
                    borderBottom: 1,
                    borderColor: 'divider',
                    color: 'text.secondary',
                    fontWeight: 600,
                    width,
                    whiteSpace: 'nowrap',
                  }}
                >
                  {h}
                </Box>
              ))}
            </Box>
          </Box>
          <Box component="tbody">
            {rows.map((row) => (
              <Box key={row.name} component="tr">
                <Box component="td" sx={{ p: 0.5, borderBottom: 1, borderColor: 'divider', verticalAlign: 'top' }}>
                  <Typography variant="body2" sx={{ fontWeight: 600, display: 'inline' }}>{row.name}</Typography>
                  {row.required && (
                    <Typography variant="caption" color="error" sx={{ ml: 0.5, display: 'inline' }}>
                      {t('agents.types.contract.requiredMarker', { defaultValue: '*' })}
                    </Typography>
                  )}
                  {row.description && (
                    <Typography variant="caption" color="text.secondary" component="div">
                      {row.description}
                    </Typography>
                  )}
                </Box>
                <Box component="td" sx={{ p: 0.5, borderBottom: 1, borderColor: 'divider', verticalAlign: 'top' }}>
                  <Chip
                    size="small"
                    variant="outlined"
                    label={row.isList
                      ? t('agents.types.contract.listOfType', { type: row.type, defaultValue: `list of {{type}}` })
                      : row.type}
                  />
                  {row.childTypeName && (
                    <Chip
                      size="small"
                      color="info"
                      variant="outlined"
                      sx={{ ml: 0.5 }}
                      label={row.childTypeName}
                    />
                  )}
                  {row.childRows.length > 0 && (
                    <Box>
                      {row.childRows.map((cr: { name: string; type: string; required?: boolean; isList?: boolean; description?: string }) => (
                        <Typography key={cr.name} variant="caption" component="div" color="text.secondary">
                          ↳ {cr.name} · {cr.isList ? `list of ${cr.type}` : cr.type}
                          {cr.required ? ' *' : ''}
                          {cr.description ? ` — ${cr.description}` : ''}
                        </Typography>
                      ))}
                    </Box>
                  )}
                </Box>
              </Box>
            ))}
          </Box>
        </Box>
      )}
    </>
  )

  if (variant === 'dialog') {
    return (
      <Box data-testid={`contract-preview-${kind}`}>
        {rowsTable}
      </Box>
    )
  }

  return (
    <Accordion
      variant="outlined"
      defaultExpanded={defaultExpanded}
      data-testid={`contract-preview-${kind}`}
      onChange={() => {}}
      slotProps={{ transition: { unmountOnExit: true } }}
    >
      <AccordionSummary expandIcon={<ExpandMoreIcon />}>
        <Box>
          <Typography variant="body2" fontWeight={600}>
            {t('agents.types.contract.previewTitle', {
              kind: kind === 'input'
                ? t('agents.types.contract.inputBoundary')
                : t('agents.types.contract.outputBoundary'),
              name: dataType.name,
              defaultValue: `{{name}} — {{kind}} contract preview`,
            })}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {t('agents.types.contract.previewHint', {
              defaultValue: 'Read-only preview. Edit this definition in the Data Type Registry.',
            })}
          </Typography>
        </Box>
      </AccordionSummary>
      <AccordionDetails>
        {rowsTable}
      </AccordionDetails>
    </Accordion>
  )
}