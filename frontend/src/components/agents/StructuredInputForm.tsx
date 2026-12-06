import { useEffect, useId, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Box,
  Button,
  Checkbox,
  FormControl,
  FormControlLabel,
  FormHelperText,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
  TextField,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import CloseIcon from '@mui/icons-material/Close'
import { FixedDateField, FixedDateTimeField } from './FixedDateTimeInputs'
import { enumPlainValues } from '../../types'
import type { AgentDataType, AgentDataTypeField } from '../../types'

interface StructuredInputFormProps {
  /** The agent's input contract data type. */
  dataType: AgentDataType
  /** Current structured values (field name → value). */
  value: Record<string, unknown>
  onChange: (value: Record<string, unknown>) => void
  /** Field-level errors (client-side mirror of the server contract). */
  errors?: Record<string, string>
  /** Registry entries used to expand one-level child fields. */
  registry?: AgentDataType[]
}

function isEmptyValue(v: unknown): boolean {
  return (
    v === undefined ||
    v === null ||
    (typeof v === 'string' && v.trim() === '') ||
    (Array.isArray(v) && v.length === 0)
  )
}

/** Type check for a single primitive/enum value (not required-ness). */
function typeViolationOf(fieldType: AgentDataTypeField, value: unknown): string | null {
  if (fieldType.type === 'enum') {
    const allowed = enumPlainValues(fieldType.enum_values ?? [])
    if (allowed.length > 0 && !allowed.includes(String(value))) {
      return 'agents.launch.enumNotAllowed'
    }
    return null
  }
  if (fieldType.type === 'number' && (typeof value !== 'number' || Number.isNaN(value))) {
    return 'agents.launch.notANumber'
  }
  if (fieldType.type === 'boolean' && typeof value !== 'boolean') {
    return 'agents.launch.notABoolean'
  }
  if (
    fieldType.type === 'child' &&
    (typeof value !== 'object' || value === null || Array.isArray(value))
  ) {
    return 'agents.launch.notAnObject'
  }
  return null
}

/**
 * Client-side validation mirroring the server contract: required flags, enum
 * membership and primitive type checks — recursing one level into child
 * fields and list rows. The server remains authoritative; these messages only
 * block an invalid submit early. Error keys use dotted paths
 * (`passengers[0].name`) matching the structured payload.
 */
export function validateStructuredInput(
  fields: AgentDataTypeField[],
  values: Record<string, unknown>,
  registry?: AgentDataType[],
): Record<string, string> {
  const errors: Record<string, string> = {}
  const byId = new Map((registry ?? []).map((dt) => [dt.id, dt]))

  const validateRecord = (
    recordFields: AgentDataTypeField[],
    record: Record<string, unknown>,
    prefix: string,
  ): void => {
    for (const field of recordFields) {
      const name = field.name.trim()
      if (!name) continue
      const key = prefix ? `${prefix}.${name}` : name
      const raw = record[name]
      if (field.required && isEmptyValue(raw)) {
        errors[key] = 'agents.launch.requiredField'
        continue
      }
      if (isEmptyValue(raw)) continue

      if (field.is_list) {
        const list = Array.isArray(raw) ? raw : [raw]
        list.forEach((item, i) => {
          const itemKey = `${key}[${i}]`
          if (field.type === 'child') {
            if (item === null || typeof item !== 'object' || Array.isArray(item)) {
              errors[itemKey] = 'agents.launch.notAnObject'
              return
            }
            const childType = field.child_data_type_id
              ? byId.get(field.child_data_type_id)
              : undefined
            if (childType) {
              validateRecord(childType.fields, item as Record<string, unknown>, itemKey)
            }
            return
          }
          const violation = typeViolationOf(field, item)
          if (violation) errors[itemKey] = violation
        })
        continue
      }

      if (field.type === 'child') {
        const violation = typeViolationOf(field, raw)
        if (violation) {
          errors[key] = violation
          continue
        }
        const childType = field.child_data_type_id
          ? byId.get(field.child_data_type_id)
          : undefined
        if (childType) {
          validateRecord(childType.fields, raw as Record<string, unknown>, key)
        }
        continue
      }

      const violation = typeViolationOf(field, raw)
      if (violation) errors[key] = violation
    }
  }

  validateRecord(fields, values, '')
  return errors
}

interface PrimitiveControlProps {
  field: AgentDataTypeField
  value: unknown
  onChange: (value: unknown) => void
  error?: string
}

function PrimitiveControl({ field, value, onChange, error }: PrimitiveControlProps) {
  const { t } = useTranslation()
  const autoId = useId()
  const label = field.name + (field.required ? ' *' : '')
  // Field descriptions render as the secondary/helper line (no error present).
  const description = field.description?.trim() || undefined
  const helper = error ? t(error, { defaultValue: 'Invalid value' }) : description
  switch (field.type) {
    case 'boolean':
      return (
        <Box>
          <FormControlLabel
            control={
              <Checkbox checked={value === true} onChange={(e) => onChange(e.target.checked)} />
            }
            label={label}
          />
          {description && !error && (
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: -0.5, ml: 4 }}>
              {description}
            </Typography>
          )}
          {error && <FormHelperText error>{t(error, { defaultValue: 'Invalid value' })}</FormHelperText>}
        </Box>
      )
    case 'number':
      return (
        <TextField
          label={label}
          type="number"
          value={value === undefined || value === null ? '' : String(value)}
          onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))}
          size="small"
          fullWidth
          error={!!error}
          helperText={helper}
        />
      )
    case 'date':
      return (
        <FixedDateField
          label={label}
          value={typeof value === 'string' ? value : undefined}
          onChange={(v) => onChange(v || undefined)}
          error={!!error}
          helper={helper}
        />
      )
    case 'datetime':
      return (
        <FixedDateTimeField
          label={label}
          value={typeof value === 'string' ? value : undefined}
          onChange={(v) => onChange(v || undefined)}
          error={!!error}
          helper={helper}
        />
      )
    case 'enum': {
      const allowed = enumPlainValues(field.enum_values ?? [])
      // Only the defined options are rendered — no placeholder. An untouched
      // field defaults to the first allowed value (pushed up so the submitted
      // payload always uses a defined option).
      const effective = typeof value === 'string' && allowed.includes(value)
        ? value
        : (allowed[0] ?? '')
      useEffect(() => {
        if (allowed.length > 0 && effective !== value) onChange(effective)
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, [effective])
      const selectId = `si-${autoId}`
      return (
        <FormControl size="small" fullWidth error={!!error}>
          <InputLabel htmlFor={selectId}>{label}</InputLabel>
          <Select
            slotProps={{ input: { id: selectId, 'data-testid': `si-${field.name}` } as Record<string, unknown> }}
            value={effective}
            label={label}
            onChange={(e) => onChange(e.target.value || undefined)}
          >
            {allowed.map((v) => (
              <MenuItem key={v} value={v}>{v}</MenuItem>
            ))}
          </Select>
          {helper && <FormHelperText>{helper}</FormHelperText>}
        </FormControl>
      )
    }
    case 'text':
      return (
        <TextField
          label={label}
          value={typeof value === 'string' ? value : ''}
          onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)}
          size="small"
          fullWidth
          multiline
          rows={4}
          error={!!error}
          helperText={helper}
        />
      )
    default:
      return (
        <TextField
          label={label}
          value={typeof value === 'string' ? value : ''}
          onChange={(e) => onChange(e.target.value || undefined)}
          size="small"
          fullWidth
          error={!!error}
          helperText={helper}
        />
      )
  }
}

interface FieldRowProps {
  field: AgentDataTypeField
  values: Record<string, unknown>
  onChange: (value: unknown) => void
  /** Dotted-path error for this field (from validateStructuredInput). */
  error?: string
  registry?: AgentDataType[]
}

function FieldRow({ field, values, onChange, error, registry }: FieldRowProps) {
  const { t } = useTranslation()
  const raw = values[field.name]
  const childType = useMemo(
    () =>
      field.type === 'child' && field.child_data_type_id
        ? (registry ?? []).find((dt) => dt.id === field.child_data_type_id) ?? null
        : null,
    [field, registry],
  )

  // ── List fields: repeatable rows with add / remove ────────────────────────
  if (field.is_list) {
    const rows: unknown[] = Array.isArray(raw) ? raw : []
    const updateRow = (index: number, value: unknown) => {
      const next = [...rows]
      next[index] = value
      onChange(next)
    }
    return (
      <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 1.5 }}>
        <Typography variant="body2" fontWeight={600} gutterBottom>
          {field.name}
          {field.required && ' *'}
          <Typography variant="caption" color="text.secondary" sx={{ ml: 1 }}>
            {t('agents.launch.listField', { defaultValue: 'list' })}
          </Typography>
        </Typography>
        {field.description?.trim() && (
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
            {field.description}
          </Typography>
        )}
        {rows.map((row, index) => {
          const rowError = error?.startsWith(`${field.name}[${index}]`) ? error : undefined
          return (
            <Box key={index} display="flex" alignItems="flex-start" gap={1} sx={{ mb: 1 }}>
              <Box sx={{ flex: 1 }}>
                {field.type === 'child' ? (
                  <ChildGroupBlock
                    field={field}
                    childType={childType}
                    value={(typeof row === 'object' && row !== null ? row : {}) as Record<string, unknown>}
                    onChange={(v) => updateRow(index, v)}
                    prefix={`${field.name}[${index}]`}
                    errors={undefined}
                    registry={registry}
                  />
                ) : (
                  <PrimitiveControl
                    field={field}
                    value={row}
                    onChange={(v) => updateRow(index, v)}
                    error={rowError}
                  />
                )}
              </Box>
              <IconButton
                size="small"
                aria-label={t('agents.launch.removeRow', { defaultValue: 'Remove row' })}
                data-testid={`remove-row-${field.name}-${index}`}
                onClick={() => onChange(rows.filter((_, i) => i !== index))}
              >
                <CloseIcon fontSize="small" />
              </IconButton>
            </Box>
          )
        })}
        <Button
          size="small"
          startIcon={<AddIcon />}
          data-testid={`add-row-${field.name}`}
          onClick={() => onChange([...rows, field.type === 'child' ? {} : undefined])}
        >
          {t('agents.launch.addRow', { defaultValue: 'Add row' })}
        </Button>
        {error && !error.startsWith(`${field.name}[`) && (
          <FormHelperText error>{t(error, { defaultValue: 'Invalid value' })}</FormHelperText>
        )}
      </Box>
    )
  }

  // ── Child fields: nested group ─────────────────────────────────────────────
  if (field.type === 'child') {
    return (
      <ChildGroupBlock
        field={field}
        childType={childType}
        value={(typeof raw === 'object' && raw !== null ? raw : {}) as Record<string, unknown>}
        onChange={(v) => onChange(v)}
        prefix={field.name}
        errors={undefined}
        registry={registry}
      />
    )
  }

  return <PrimitiveControl field={field} value={raw} onChange={onChange} error={error} />
}

interface ChildGroupBlockProps {
  field: AgentDataTypeField
  childType: AgentDataType | null
  value: Record<string, unknown>
  onChange: (value: Record<string, unknown>) => void
  prefix: string
  /** Errors keyed by dotted path under this group. */
  errors?: Record<string, string>
  registry?: AgentDataType[]
}

function ChildGroupBlock({
  field,
  childType,
  value,
  onChange,
  prefix,
  errors,
  registry,
}: ChildGroupBlockProps) {
  const { t } = useTranslation()
  return (
    <Box
      sx={{
        border: 1,
        borderColor: 'divider',
        borderRadius: 1,
        p: 1.5,
        display: 'flex',
        flexDirection: 'column',
        gap: 1.5,
        bgcolor: 'grey.50',
      }}
    >
      <Typography variant="body2" fontWeight={600}>
        {field.name}
        {field.required && ' *'}
        {childType && (
          <Typography variant="caption" color="text.secondary" sx={{ ml: 1 }}>
            {childType.name}
          </Typography>
        )}
      </Typography>
      {field.description?.trim() && (
        <Typography variant="caption" color="text.secondary" display="block">
          {field.description}
        </Typography>
      )}
      {!childType && (
        <Typography variant="caption" color="warning.main">
          {t('agents.launch.childTypeUnavailable', {
            defaultValue: 'Child definition unavailable — provide values via raw JSON instead.',
          })}
        </Typography>
      )}
      {(childType?.fields ?? []).map((cf) => {
        const childErrorKey = `${prefix}.${cf.name}`
        return (
          <FieldRow
            key={cf.name}
            field={cf}
            values={value}
            onChange={(v) => onChange({ ...value, [cf.name]: v })}
            error={errors?.[childErrorKey]}
            registry={registry}
          />
        )
      })}
    </Box>
  )
}

/**
 * Structured launch input (task 5.11): derives a typed form from the agent's
 * input contract data type — primitive controls, enum selects limited to the
 * allowed values, child fields as nested groups and list fields as repeatable
 * rows with add/remove. Submitting produces structured records (never a
 * delimited string). Agents without an input data type keep the free-prompt
 * entry unchanged.
 */
export function StructuredInputForm({
  dataType,
  value,
  onChange,
  errors,
  registry,
}: StructuredInputFormProps) {
  const { t } = useTranslation()

  return (
    <Box data-testid="structured-input-form" sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {dataType.fields.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {t('agents.launch.noInputFields', { defaultValue: 'This input contract defines no fields.' })}
        </Typography>
      )}
      {dataType.fields.map((field) => (
        <FieldRow
          key={field.name}
          field={field}
          values={value}
          onChange={(v) => onChange({ ...value, [field.name]: v })}
          error={errors?.[field.name]}
          registry={registry}
        />
      ))}
    </Box>
  )
}
