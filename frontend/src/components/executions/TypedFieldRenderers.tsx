import { Box, Chip, Switch, Typography } from '@mui/material'
import { useTranslation } from 'react-i18next'
import type { DataTypeFieldType } from '../../types'

// ── Shared props ───────────────────────────────────────────────────────────────

interface FieldRendererProps {
  value: unknown
}

// ── BooleanFieldValue ──────────────────────────────────────────────────────────

export function BooleanFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()
  const isChecked = value === true || value === 'true' || value === 1

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  return (
    <Switch
      checked={isChecked}
      disabled
      size="small"
      sx={{ '& .MuiSwitch-track': { opacity: 0.5 } }}
    />
  )
}

// ── DateFieldValue ─────────────────────────────────────────────────────────────

export function DateFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  if (value === '') {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.empty', { defaultValue: 'empty' })}
      </Typography>
    )
  }

  // Display the stored value verbatim — the picker stores ``YYYY-MM-DD``,
  // which is exactly the format the field description and schema contract
  // promise (locale re-formatting made the UI contradict the description).
  const dateStr = typeof value === 'string' ? value : String(value)

  return <Typography variant="body2">{dateStr}</Typography>
}

// ── DateTimeFieldValue ────────────────────────────────────────────────────────

export function DateTimeFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  if (value === '') {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.empty', { defaultValue: 'empty' })}
      </Typography>
    )
  }

  // Stored verbatim from the ``datetime-local`` picker: ``YYYY-MM-DDTHH:MM``.
  // Displayed with a space instead of the ``T`` separator for readability.
  const raw = typeof value === 'string' ? value : String(value)

  return <Typography variant="body2">{raw.replace('T', ' ')}</Typography>
}

// ── ChildFieldValue / child list rendering ────────────────────────────────────

/** Flatten one child row into ordered key → display string pairs. */
function childRowEntries(row: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(row).map(([k, v]) => [
    k,
    v === null || v === undefined ? '' : String(v),
  ])
}

/**
 * A single child object rendered as a compact key/value card.
 */
export function ChildFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  if (typeof value !== 'object' || Array.isArray(value)) {
    return <Typography variant="body2">{String(value)}</Typography>
  }

  return (
    <Box sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 2, rowGap: 0.5, py: 0.25 }}>
      {childRowEntries(value as Record<string, unknown>).map(([k, v]) => (
        <Box key={k} sx={{ display: 'flex', gap: 0.5 }}>
          <Typography variant="body2" color="text.secondary">{k}:</Typography>
          <Typography variant="body2">{v}</Typography>
        </Box>
      ))}
    </Box>
  )
}

/**
 * A list of child rows rendered as a compact table (columns = the union of
 * row keys), replacing the raw JSON dump previously shown for child lists.
 */
export function ChildListFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (!Array.isArray(value) || value.length === 0) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.emptyList', { defaultValue: 'No items' })}
      </Typography>
    )
  }

  const rows = value.filter(
    (r): r is Record<string, unknown> => typeof r === 'object' && r !== null && !Array.isArray(r),
  )
  if (rows.length === 0) {
    return <Typography variant="body2">{value.map(String).join(', ')}</Typography>
  }

  const columns = Array.from(new Set(rows.flatMap((r) => Object.keys(r))))

  return (
    <Box sx={{ overflowX: 'auto' }}>
      <Box
        component="table"
        sx={{
          borderCollapse: 'collapse',
          minWidth: '100%',
          '& th, & td': {
            borderBottom: '1px solid',
            borderColor: 'divider',
            px: 1.5,
            py: 0.75,
            textAlign: 'left',
            whiteSpace: 'nowrap',
          },
          '& th': {
            fontSize: 11,
            fontWeight: 600,
            textTransform: 'uppercase',
            letterSpacing: 0.3,
            color: 'text.secondary',
            bgcolor: 'action.hover',
          },
        }}
      >
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((c) => {
                const v = row[c]
                return (
                  <td key={c}>
                    <Typography variant="body2">
                      {v === null || v === undefined ? '—' : String(v)}
                    </Typography>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </Box>
    </Box>
  )
}

// ── EnumFieldValue ─────────────────────────────────────────────────────────────

export function EnumFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  const label = typeof value === 'string' ? value : String(value)

  return <Chip label={label} size="small" variant="outlined" color="primary" />
}

// ── NumberFieldValue ───────────────────────────────────────────────────────────

export function NumberFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  const num = typeof value === 'number' ? value : Number(value)

  if (Number.isNaN(num)) {
    return <Typography variant="body2">{String(value)}</Typography>
  }

  return (
    <Typography variant="body2">
      {num.toLocaleString(undefined, {
        maximumFractionDigits: 6,
        minimumFractionDigits: num % 1 !== 0 ? undefined : 0,
      })}
    </Typography>
  )
}

// ── StringFieldValue ───────────────────────────────────────────────────────────

export function StringFieldValue({ value }: FieldRendererProps) {
  const { t } = useTranslation()

  if (value === null || value === undefined) {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.null', { defaultValue: 'null' })}
      </Typography>
    )
  }

  const str = typeof value === 'string' ? value : String(value)

  if (str === '') {
    return (
      <Typography variant="body2" color="text.disabled" fontStyle="italic">
        {t('typedField.empty', { defaultValue: 'empty' })}
      </Typography>
    )
  }

  // Long strings get monospace styling
  if (str.length > 100) {
    return (
      <Typography
        variant="body2"
        sx={{
          fontFamily: 'monospace',
          fontSize: 12,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          maxHeight: 120,
          overflow: 'auto',
          bgcolor: '#FAFBFC',
          border: 1,
          borderColor: 'divider',
          borderRadius: 0.5,
          p: 1,
        }}
      >
        {str}
      </Typography>
    )
  }

  return <Typography variant="body2">{str}</Typography>
}

// ── Renderer dispatch ──────────────────────────────────────────────────────────

export function renderFieldValue(fieldType: DataTypeFieldType, value: unknown, key: string) {
  switch (fieldType) {
    case 'boolean':
      return <BooleanFieldValue key={key} value={value} />
    case 'date':
      return <DateFieldValue key={key} value={value} />
    case 'datetime':
      return <DateTimeFieldValue key={key} value={value} />
    case 'enum':
      return <EnumFieldValue key={key} value={value} />
    case 'child':
      return <ChildFieldValue key={key} value={value} />
    case 'number':
      return <NumberFieldValue key={key} value={value} />
    case 'string':
      return <StringFieldValue key={key} value={value} />
    default:
      return <StringFieldValue key={key} value={value} />
  }
}
