import dayjs from 'dayjs'
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider'
import { AdapterDayjs } from '@mui/x-date-pickers/AdapterDayjs'
import { DatePicker } from '@mui/x-date-pickers/DatePicker'
import { DateTimePicker } from '@mui/x-date-pickers/DateTimePicker'
import type { SxProps, Theme } from '@mui/material'

/**
 * Fixed-format date/time inputs for typed data-type fields.
 *
 * The browser-native ``<input type="date">`` renders its display in the
 * browser locale (e.g. ``30/11/2026`` on en-AU), which contradicts the
 * ``YYYY-MM-DD`` storage format the schema contract, field descriptions and
 * the model-facing prompt all promise. These wrappers use MUI X pickers with
 * an EXPLICIT fixed format so what the user sees is exactly what is stored:
 *
 * - ``FixedDateField``      → display ``YYYY-MM-DD``,      stores ``YYYY-MM-DD``
 * - ``FixedDateTimeField``  → display ``YYYY-MM-DD HH:mm``, stores ``YYYY-MM-DDTHH:mm``
 */

interface FixedFieldProps {
  label: string
  /** Stored string value (``YYYY-MM-DD`` / ``YYYY-MM-DDTHH:mm``) or undefined. */
  value: string | undefined
  onChange: (value: string | undefined) => void
  error?: boolean
  helper?: string
  sx?: SxProps<Theme>
}

const STORAGE_DATE_FORMAT = 'YYYY-MM-DD'
const DISPLAY_DATETIME_FORMAT = 'YYYY-MM-DD HH:mm'
const STORAGE_DATETIME_FORMAT = 'YYYY-MM-DDTHH:mm'

export function FixedDateField({ label, value, onChange, error, helper, sx }: FixedFieldProps) {
  return (
    <LocalizationProvider dateAdapter={AdapterDayjs}>
      <DatePicker
        label={label}
        format={STORAGE_DATE_FORMAT}
        value={value ? dayjs(value, STORAGE_DATE_FORMAT) : null}
        onChange={(v) => onChange(v ? v.format(STORAGE_DATE_FORMAT) : undefined)}
        slotProps={{
          textField: { size: 'small', fullWidth: true, error, helperText: helper, sx },
        }}
      />
    </LocalizationProvider>
  )
}

export function FixedDateTimeField({ label, value, onChange, error, helper, sx }: FixedFieldProps) {
  return (
    <LocalizationProvider dateAdapter={AdapterDayjs}>
      <DateTimePicker
        label={label}
        format={DISPLAY_DATETIME_FORMAT}
        ampm={false}
        value={value ? dayjs(value, STORAGE_DATETIME_FORMAT) : null}
        onChange={(v) => onChange(v ? v.format(STORAGE_DATETIME_FORMAT) : undefined)}
        slotProps={{
          textField: { size: 'small', fullWidth: true, error, helperText: helper, sx },
        }}
      />
    </LocalizationProvider>
  )
}

export type { FixedFieldProps as FixedDateTimeFieldProps }
