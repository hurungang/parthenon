import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  MenuItem,
  Switch,
  Tab,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward'
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward'
import DragIndicatorIcon from '@mui/icons-material/DragIndicator' 
import DeleteIcon from '@mui/icons-material/Delete'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { EnumValuesEditor } from './EnumValuesEditor'
import { DataTypeSchemaSourceEditor } from './DataTypeSchemaSourceEditor'
import {
  useCreateDataType,
  useUpdateDataType,
  useValidateDataTypeSource,
  useDataTypes,
} from '../../hooks/useDataTypes'
import {
  contractPreviewRows,
  fieldsToSchema,
  childOptions,
  schemaSummary,
} from '../../utils/dataTypeContract'
import type {
  AgentDataType,
  AgentDataTypeField,
  CreateAndAssignResult,
  DataTypeFieldType,
  DataTypeParentReference,
} from '../../types'

interface DataTypeFormDialogProps {
  open: boolean
  editDataType: AgentDataType | null
  onClose: () => void
  /**
   * Invoked after a successful save. In create mode the created data type is
   * passed as a create-and-assign result; existing callers may ignore it.
   */
  onSaved: (result?: CreateAndAssignResult) => Promise<void>
}

const FIELD_TYPE_OPTIONS: DataTypeFieldType[] = [
  'string',
  'text',
  'number',
  'boolean',
  'date',
  'datetime',
  'enum',
  'child',
]

function emptyField(): AgentDataTypeField {
  return {
    name: '',
    type: 'string',
    enum_values: null,
    required: false,
    default: undefined,
    is_list: false,
    child_data_type_id: null,
    child_data_type_slug: null,
  }
}

/** Render one parent reference ("Parent ×field" lines) for warnings. */
function ParentList({ parents }: { parents: DataTypeParentReference[] }) {
  const { t } = useTranslation()
  return (
    <Box component="ul" sx={{ mt: 0.5, pl: 2, mb: 0 }}>
      {parents.map((p) => (
        <li key={p.id}>
          <Typography variant="body2">
            {p.name} · {t('admin.dataTypes.parentFieldList', { fields: p.fields.map((f) => f.field_name).join(', ') })}
          </Typography>
        </li>
      ))}
    </Box>
  )
}

/**
 * Create / edit dialog for Agent Data Types.
 *
 * Two tabs over ONE definition: guided **Fields** and the **Schema source**
 * (canonical JSON, validate + apply). Tab switching never discards content.
 * Source-only (non-guided-representable) definitions stay in the source view
 * with a warning; the save path is identical from both tabs.
 *
 * Follows the Dialog Error Handling Standard (dialogError first in content).
 */
export function DataTypeFormDialog({
  open,
  editDataType,
  onClose,
  onSaved,
}: DataTypeFormDialogProps) {
  const { t } = useTranslation()
  const createMutation = useCreateDataType()
  const updateMutation = useUpdateDataType()
  const validateSourceMutation = useValidateDataTypeSource()
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [saving, setSaving] = useState(false)

  // Registry (for the child picker + one-level preview).
  const { data: registryResponse } = useDataTypes({ page: 1, page_size: 100 })
  const registryItems = useMemo(() => registryResponse?.items ?? [], [registryResponse])
  const dataTypesById = useMemo(
    () => new Map(registryItems.map((dt) => [dt.id, dt])),
    [registryItems],
  )

  // Form state
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [description, setDescription] = useState('')
  const [fields, setFields] = useState<AgentDataTypeField[]>([emptyField()])

  // Source-tab state
  const [activeTab, setActiveTab] = useState<'fields' | 'source'>('fields')
  /**
   * The source text is GENERATED from the guided fields until the user edits
   * it directly (then their text is authoritative). Tab switching never
   * discards either view.
   */
  const [sourceEditedText, setSourceEditedText] = useState<string | null>(null)
  const [sourceValidated, setSourceValidated] = useState(false)
  const [sourceValid, setSourceValid] = useState(false)
  const [sourceRepresentable, setSourceRepresentable] = useState(true)
  const [sourceProblems, setSourceProblems] = useState<Array<{ field: string | null; message: string }>>([])
  /** True when the definition cannot be displayed by the guided editor. */
  const [guidedBlocked, setGuidedBlocked] = useState(false)
  /** Snapshot of the last valid guided definition (explicit reload action). */
  const [lastValidGuidedFields, setLastValidGuidedFields] = useState<AgentDataTypeField[] | null>(null)

  const isEditing = !!editDataType

  // Populate form when opening
  useEffect(() => {
    if (open) {
      setDialogError(null)
      setSaving(false)
      setSourceValidated(false)
      setSourceValid(false)
      setSourceProblems([])
      validateSourceMutation.reset()
      if (editDataType) {
        setName(editDataType.name)
        setSlug(editDataType.slug)
        setDescription(editDataType.description ?? '')
        const initialFields =
          editDataType.fields.length > 0
            ? editDataType.fields.map((f) => ({ ...f }))
            : [emptyField()]
        setFields(initialFields)
        setLastValidGuidedFields(initialFields)
        const representable = editDataType.is_guided_representable !== false
        const source = editDataType.schema
          ? JSON.stringify(editDataType.schema, null, 2)
          : JSON.stringify(fieldsToSchema(initialFields), null, 2)
        setSourceEditedText(representable ? null : source)
        // Source-only definitions open in the source view with a warning.
        if (!representable) {
          setActiveTab('source')
          setGuidedBlocked(true)
          setSourceValidated(true)
          setSourceValid(true)
          setSourceRepresentable(false)
        } else {
          setActiveTab('fields')
          setGuidedBlocked(false)
          setSourceRepresentable(true)
        }
      } else {
        setName('')
        setSlug('')
        setDescription('')
        setFields([emptyField()])
        setLastValidGuidedFields([emptyField()])
        setActiveTab('fields')
        setSourceEditedText(null)
        setGuidedBlocked(false)
        setSourceRepresentable(true)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, editDataType])

  const handleAddField = () => {
    setFields((prev) => [...prev, emptyField()])
  }

  // Drag-to-reorder field rows (HTML5 DnD — no extra dependency).
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const handleFieldDrop = (targetIndex: number) => {
    setFields((prev) => {
      if (dragIndex === null || dragIndex === targetIndex) return prev
      const next = [...prev]
      const [moved] = next.splice(dragIndex, 1)
      next.splice(targetIndex, 0, moved)
      return next
    })
    setDragIndex(null)
  }
  const handleFieldMove = (index: number, dir: -1 | 1) => {
    const target = index + dir
    if (target < 0 || target >= fields.length) return
    setFields((prev) => {
      const next = [...prev]
      const [moved] = next.splice(index, 1)
      next.splice(target, 0, moved)
      return next
    })
    setDragIndex(null)
  }
  const handleRemoveField = (index: number) => {
    setFields((prev) => prev.filter((_, i) => i !== index))
  }

  const handleFieldChange = (index: number, key: keyof AgentDataTypeField, value: unknown) => {
    setFields((prev) => prev.map((f, i) => (i === index ? ({ ...f, [key]: value } as AgentDataTypeField) : f)))
  }

  // Auto-generate slug from name on create
  const handleNameChange = (value: string) => {
    setName(value)
    if (!isEditing && !slug) {
      setSlug(
        value
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, '-')
          .replace(/^-+|-+$/g, ''),
      )
    }
  }

  // ── Source tab: validate + apply ──────────────────────────────────────────

  const handleValidateSource = async () => {
    try {
      setSourceProblems([])
      const parsed: unknown = JSON.parse(sourceText)
      const result = await validateSourceMutation.mutateAsync({ schema: parsed as Record<string, unknown> })
      setSourceValidated(true)
      setSourceValid(result.valid)
      setSourceRepresentable(result.is_guided_representable)
      setSourceProblems(result.problems)
    } catch (err) {
      // JSON parse failure or API error — surface as a problem entry.
      setSourceValidated(true)
      setSourceValid(false)
      setSourceRepresentable(false)
      const message = err instanceof SyntaxError ? (err as SyntaxError).message : t('admin.dataTypes.sourceNotJson')
      setSourceProblems([{ field: null, message }])
    }
  }

  const handleApplySource = () => {
    if (!sourceValid) return
    const result = validateSourceMutation.data
    if (result?.fields && result.fields.length > 0) {
      setFields(result.fields.map((f) => ({ ...f })))
      setLastValidGuidedFields(result.fields.map((f) => ({ ...f })))
    }
    setGuidedBlocked(!sourceRepresentable)
    if (sourceRepresentable) setActiveTab('fields')
  }

  /** Explicit action: discard the source edit and reload the last valid guided definition. */
  const handleReloadLastValidGuided = () => {
    const restored = lastValidGuidedFields ?? [emptyField()]
    setFields(restored.map((f) => ({ ...f })))
    setSourceEditedText(null)
    setGuidedBlocked(false)
    setSourceValidated(true)
    setSourceValid(true)
    setSourceRepresentable(true)
    setSourceProblems([])
    setActiveTab('fields')
  }

  // ── Derived save state ────────────────────────────────────────────────────

  const baseValid = name.trim().length > 0 && slug.trim().length > 0 && fields.length > 0
  const saveEnabled = guidedBlocked ? baseValid && sourceValid : baseValid

  const dependentParents = editDataType?.dependent_parents ?? []
  const usage = editDataType?.usage ?? null
  const hasConsumers =
    dependentParents.length > 0 || (usage?.total_dependents ?? 0) > 0

  const previewRows = useMemo(
    () => (guidedBlocked ? [] : contractPreviewRows(fields, dataTypesById)),
    [fields, dataTypesById, guidedBlocked],
  )
  const sourceSummary = useMemo(
    () => schemaSummary(sourceValidated ? undefined : editDataType?.schema ?? null),
    [sourceValidated, editDataType],
  )

  const handleSave = async () => {
    if (!saveEnabled) return
    try {
      setDialogError(null)
      setSaving(true)
      // Canonical definition wins server-side; when the guided editor cannot
      // represent the definition we always send the schema (never silently
      // drop the source-only content).
      const payload = guidedBlocked
        ? {
            name: name.trim(),
            slug: slug.trim(),
            description: description.trim() || null,
            schema: JSON.parse(sourceText) as Record<string, unknown>,
          }
        : {
            name: name.trim(),
            slug: slug.trim(),
            description: description.trim() || null,
            fields: fields.filter((f) => f.name.trim().length > 0),
          }

      if (editDataType) {
        await updateMutation.mutateAsync({ id: editDataType.id, payload })
      } else {
        const created = await createMutation.mutateAsync(payload)
        await onSaved({ id: created.id, label: created.name })
        onClose()
        return
      }

      await onSaved()
      onClose()
    } catch (err) {
      setDialogError(err)
    } finally {
      setSaving(false)
    }
  }

  const childOpts = useMemo(
    () => childOptions(editDataType?.id ?? null, registryItems),
    [registryItems, editDataType],
  )

  // Generated from the guided state until the user edits the source directly.
  const derivedSource = useMemo(
    () => JSON.stringify(fieldsToSchema(fields), null, 2),
    [fields],
  )
  const sourceText = sourceEditedText ?? derivedSource

  /** Preview label for a field type — `text` shows as multi-line text. */
  const fieldPreviewType = (type: string): string =>
    type === 'text' ? t('admin.dataTypes.typeTextMultiline', { defaultValue: 'multi-line text' }) : type

  return (
    <Dialog
      open={open}
      onClose={() => { onClose(); setDialogError(null) }}
      maxWidth="md"
      fullWidth
    >
      <DialogTitle>
        {isEditing ? t('admin.dataTypes.edit') : t('admin.dataTypes.create')}
      </DialogTitle>

      <DialogContent dividers>
        {/* Dialog Error Handling Standard: error displayed FIRST */}
        {dialogError !== null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}

        <Box display="flex" flexDirection="column" gap={2} pt={1}>
          {/* Name & Slug */}
          <TextField
            label={t('admin.dataTypes.name')}
            value={name}
            onChange={(e) => handleNameChange(e.target.value)}
            fullWidth
            required
          />
          <TextField
            label={t('admin.dataTypes.slug')}
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            fullWidth
            required
            helperText={t('admin.dataTypes.slugHelper')}
          />
          <TextField
            label={t('admin.dataTypes.description')}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            fullWidth
            multiline
            rows={2}
          />

          {/* Consumer warning: editing a definition that is used elsewhere. */}
          {isEditing && hasConsumers && (
            <Alert severity="warning" data-testid="consumer-warning">
              <Typography variant="body2" fontWeight={600}>
                {t('admin.dataTypes.consumerWarning')}
              </Typography>
              {dependentParents.length > 0 && (
                <>
                  <Typography variant="body2">{t('admin.dataTypes.usedAsChild')}</Typography>
                  <ParentList parents={dependentParents} />
                </>
              )}
              {(usage?.output_agent_types?.length ?? 0) > 0 && (
                <Typography variant="body2">
                  {t('admin.dataTypes.usedAsOutput', {
                    names: usage!.output_agent_types.map((a) => a.name).join(', '),
                  })}
                </Typography>
              )}
              {(usage?.input_agent_types?.length ?? 0) > 0 && (
                <Typography variant="body2">
                  {t('admin.dataTypes.usedAsInput', {
                    names: usage!.input_agent_types.map((a) => a.name).join(', '),
                  })}
                </Typography>
              )}
              {(usage?.decision_tools?.length ?? 0) > 0 && (
                <Typography variant="body2">
                  {t('admin.dataTypes.usedByDecisionTools', {
                    names: usage!.decision_tools.map((d) => d.name).join(', '),
                  })}
                </Typography>
              )}
            </Alert>
          )}

          {/* Source-only warning: visible from BOTH tabs so it is never missed. */}
          {guidedBlocked && (
            <Alert
              severity="warning"
              action={
                lastValidGuidedFields && (
                  <Button color="inherit" size="small" onClick={handleReloadLastValidGuided}>
                    {t('admin.dataTypes.loadLastValidGuided')}
                  </Button>
                )
              }
              data-testid="guided-blocked-warning"
            >
              {t('admin.dataTypes.guidedUnavailableWarning')}
            </Alert>
          )}

          {/* Guided/source tabs over ONE definition. */}
          <Tabs
            value={activeTab}
            onChange={(_, v: 'fields' | 'source') => setActiveTab(v)}
            data-testid="definition-tabs"
          >
            <Tab value="fields" label={t('admin.dataTypes.tabFields')} />
            <Tab value="source" label={t('admin.dataTypes.tabSource')} />
          </Tabs>

          {activeTab === 'fields' && (
            <Box>
              <Box display="flex" justifyContent="space-between" alignItems="center" mb={1}>
                <Typography variant="subtitle2">{t('admin.dataTypes.fields')}</Typography>
                <Button size="small" startIcon={<AddIcon />} onClick={handleAddField}>
                  {t('admin.dataTypes.addField')}
                </Button>
              </Box>

              {fields.length === 0 && (
                <Typography variant="body2" color="text.secondary">
                  {t('admin.dataTypes.atLeastOneField')}
                </Typography>
              )}

              {fields.map((field, index) => {
                const child =
                  field.type === 'child' && field.child_data_type_id
                    ? dataTypesById.get(field.child_data_type_id)
                    : undefined
                return (
                  <Box
                    key={index}
                    onDragOver={(e) => {
                      if (dragIndex !== null && dragIndex !== index) e.preventDefault()
                    }}
                    onDrop={(e) => {
                      e.preventDefault()
                      handleFieldDrop(index)
                    }}
                    sx={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 1,
                      mb: 1.5,
                      p: 1.5,
                      border: 1,
                      borderColor: 'divider',
                      borderRadius: 1,
                      flexWrap: 'wrap',
                      opacity: dragIndex === index ? 0.5 : 1,
                    }}
                  >
                    {/* Reorder controls: drag handle + explicit arrows
                        (consistent with the SOP editor step ordering). */}
                    <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', mr: 0.5 }}>
                      <Tooltip title={t('admin.dataTypes.dragField', { defaultValue: 'Drag to reorder' })}>
                        <Box
                          draggable
                          onDragStart={(e) => {
                            setDragIndex(index)
                            e.dataTransfer.effectAllowed = 'move'
                            e.dataTransfer.setData('text/plain', String(index))
                          }}
                          onDragEnd={() => setDragIndex(null)}
                          data-testid={`field-drag-handle-${index}`}
                          sx={{ cursor: 'grab', display: 'flex', color: 'text.secondary' }}
                        >
                          <DragIndicatorIcon fontSize="small" />
                        </Box>
                      </Tooltip>
                      <IconButton size="small" aria-label={t('admin.dataTypes.moveFieldUp', { defaultValue: 'Move field up' })} disabled={index === 0} onClick={() => handleFieldMove(index, -1)}>
                        <ArrowUpwardIcon sx={{ fontSize: 16 }} />
                      </IconButton>
                      <IconButton size="small" aria-label={t('admin.dataTypes.moveFieldDown', { defaultValue: 'Move field down' })} disabled={index === fields.length - 1} onClick={() => handleFieldMove(index, 1)}>
                        <ArrowDownwardIcon sx={{ fontSize: 16 }} />
                      </IconButton>
                    </Box>
                    {/* Field name */}
                    <TextField
                      label={t('admin.dataTypes.fieldName')}
                      value={field.name}
                      onChange={(e) => handleFieldChange(index, 'name', e.target.value)}
                      size="small"
                      sx={{ minWidth: 150, flex: 1 }}
                    />

                    {/* Field type selector */}
                    <TextField
                      label={t('admin.dataTypes.fieldType')}
                      value={field.type}
                      onChange={(e) => {
                        const newType = e.target.value as DataTypeFieldType
                        handleFieldChange(index, 'type', newType)
                        // Reset type-specific state when switching.
                        if (newType !== 'enum') handleFieldChange(index, 'enum_values', null)
                        if (newType !== 'child') {
                          handleFieldChange(index, 'child_data_type_id', null)
                          handleFieldChange(index, 'child_data_type_slug', null)
                        }
                      }}
                      select
                      size="small"
                      sx={{ minWidth: 120 }}
                    >
                      {FIELD_TYPE_OPTIONS.map((opt) => (
                        <MenuItem key={opt} value={opt}>
                          {t(`admin.dataTypes.type_${opt}`)}
                        </MenuItem>
                      ))}
                    </TextField>

                    {/* Child data-type picker (type === 'child'). */}
                    {field.type === 'child' && (
                      <TextField
                        label={t('admin.dataTypes.childSelect')}
                        value={field.child_data_type_id ?? ''}
                        onChange={(e) => {
                          const id = e.target.value || null
                          const childType = id ? dataTypesById.get(id) : undefined
                          handleFieldChange(index, 'child_data_type_id', id)
                          handleFieldChange(index, 'child_data_type_slug', childType?.slug ?? null)
                        }}
                        select
                        size="small"
                        sx={{ minWidth: 200 }}
                        helperText={t('admin.dataTypes.childSelectHelper')}
                      >
                        {childOpts.map((opt) => (
                          <MenuItem key={opt.id} value={opt.id} disabled={opt.disabled}>
                            {opt.name}
                            {opt.disabled ? ` — ${t(opt.reasonKey!)}` : ''}
                          </MenuItem>
                        ))}
                      </TextField>
                    )}

                    {/* Field description */}
                    <TextField
                      label={t('admin.dataTypes.fieldDescription')}
                      value={field.description ?? ''}
                      onChange={(e) => handleFieldChange(index, 'description', e.target.value)}
                      size="small"
                      placeholder={t('admin.dataTypes.fieldDescriptionHint')}
                      sx={{ minWidth: 200, flex: 2 }}
                    />

                    {/* Enum values (conditional): nested sub-block under the field row */}
                    {field.type === 'enum' && (
                      <EnumValuesEditor
                        values={field.enum_values}
                        onChange={(vals) => handleFieldChange(index, 'enum_values', vals)}
                      />
                    )}

                    {/* Child structure inline (one level). */}
                    {field.type === 'child' && (
                      <Box sx={{ width: '100%', mt: 0.5 }}>
                        {child ? (
                          <>
                            <Typography variant="caption" color="text.secondary" data-testid={`child-structure-${index}`}>
                              ↳ {t('admin.dataTypes.childFieldsOf', { name: child.name })}
                            </Typography>
                            <Typography variant="caption" color="text.secondary" display="block" sx={{ pl: 2 }}>
                              {(child.fields ?? [])
                                .map((cf) => `${cf.name}: ${cf.is_list ? `list of ${cf.type}` : cf.type}`)
                                .join(' · ')}
                            </Typography>
                          </>
                        ) : (
                          <Typography variant="caption" color="error">
                            {t('admin.dataTypes.childSelectRequired')}
                          </Typography>
                        )}
                      </Box>
                    )}

                    {/* List toggle */}
                    <FormControlLabel
                      control={
                        <Switch
                          size="small"
                          checked={field.is_list ?? false}
                          onChange={(e) => handleFieldChange(index, 'is_list', e.target.checked)}
                        />
                      }
                      label={t('admin.dataTypes.isList')}
                      sx={{ mr: 0 }}
                    />

                    {/* Required toggle */}
                    <FormControlLabel
                      control={
                        <Switch
                          size="small"
                          checked={field.required ?? false}
                          onChange={(e) => handleFieldChange(index, 'required', e.target.checked)}
                        />
                      }
                      label={t('admin.dataTypes.required')}
                      sx={{ mr: 0 }}
                    />

                    {/* Remove button */}
                    <Tooltip title={t('admin.dataTypes.removeField')}>
                      <span>
                        <IconButton
                          size="small"
                          color="error"
                          onClick={() => handleRemoveField(index)}
                          disabled={fields.length <= 1}
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </span>
                    </Tooltip>
                  </Box>
                )
              })}
            </Box>
          )}

          {activeTab === 'source' && (
            <DataTypeSchemaSourceEditor
              value={sourceText}
              onChange={(v) => setSourceEditedText(v)}
              onValidate={handleValidateSource}
              onApply={handleApplySource}
              canApply={sourceValid}
              validated={sourceValidated}
              validating={validateSourceMutation.isPending}
              isGuidedRepresentable={sourceRepresentable}
              problems={sourceProblems}
            />
          )}

          {/* Resolved schema preview — updates from either tab. */}
          <Box data-testid="resolved-schema-preview">
            <Typography variant="subtitle2">{t('admin.dataTypes.resolvedSchema')}</Typography>
            {guidedBlocked ? (
              <Typography variant="body2" color="text.secondary">
                {t('admin.dataTypes.resolvedSchemaSourceOnly', {
                  properties: sourceSummary.propertyCount,
                  lists: sourceSummary.listCount,
                })}
              </Typography>
            ) : (
              <Box sx={{ mt: 0.5, pl: 1 }}>
                {previewRows.length === 0 ? (
                  <Typography variant="body2" color="text.secondary">
                    {t('admin.dataTypes.atLeastOneField')}
                  </Typography>
                ) : (
                  previewRows.map((row) => (
                    <Box key={row.name} sx={{ mb: 0.5 }}>
                      <Typography variant="body2" fontFamily="monospace">
                        {row.name}: {row.isList ? t('admin.dataTypes.listOfType', { type: row.childTypeName ?? fieldPreviewType(row.type) }) : (row.childTypeName ?? fieldPreviewType(row.type))}
                        {row.required ? ` · ${t('admin.dataTypes.required')}` : ''}
                      </Typography>
                      {row.childTypeName && (
                        <Typography variant="caption" color="text.secondary" display="block" sx={{ pl: 2 }}>
                          ↳ {t('admin.dataTypes.childFieldsOf', { name: row.childTypeName })}
                          {row.childRows.length > 0 && ` — ${row.childRows.map((cr) => `${cr.name}: ${cr.isList ? `list of ${cr.type}` : cr.type}`).join(' · ')}`}
                        </Typography>
                      )}
                    </Box>
                  ))
                )}
              </Box>
            )}
          </Box>
        </Box>
      </DialogContent>

      <DialogActions>
        <Button onClick={() => { onClose(); setDialogError(null) }}>
          {t('app.cancel')}
        </Button>
        <Button
          variant="contained"
          onClick={handleSave}
          disabled={!saveEnabled || saving}
          data-testid="save-data-type"
        >
          {saving ? t('app.saving') : t('app.save')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}
