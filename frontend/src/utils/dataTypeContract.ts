/**
 * Pure client-side helpers for the data-type contract model.
 *
 * Mirrors (a readable subset of) the backend canonicalizer
 * (``backend/app/services/data_types/schema_canonicalizer.py``): guided field
 * list ↔ canonical JSON Schema projection, schema summaries, preview rows with
 * one-level child expansion, and child-selection eligibility. NO fetching —
 * callers supply the registry data.
 */

import type {
  AgentDataType,
  AgentDataTypeField,
  CanonicalSchema,
} from '../types'

/** Extension carrying the child data type's id on a child-bearing property. */
export const CHILD_ID_KEY = 'x-parthenon-data-type-id'
/** Extension carrying the child data type's slug (readability only). */
export const CHILD_SLUG_KEY = 'x-parthenon-data-type-slug'
/** Extension preserving per-enum-value descriptions. */
export const ENUM_VALUES_KEY = 'x-parthenon-enum-values'
/** Extension marking a string property as multi-line free text (field type `text`). */
export const MULTILINE_KEY = 'x-parthenon-multiline'

/** One renderable preview row of the resolved contract. */
export interface ContractPreviewRow {
  name: string
  /** Guided field type key ('string' | 'number' | …). */
  type: string
  /** Field description (shown as a secondary line in previews and forms). */
  description: string
  required: boolean
  isList: boolean
  /** Child data type name when the field references another data type. */
  childTypeName: string | null
  /** Child's own fields expanded ONE level (empty otherwise). */
  childRows: Array<{ name: string; type: string; description?: string; required: boolean; isList: boolean }>
}

/** Why a data type is not eligible as a child target (drives the disabled reason). */
export type ChildOptionReason = 'self' | 'has_child' | 'is_child'

/** One option of the child data-type picker. */
export interface ChildOption {
  id: string
  name: string
  disabled: boolean
  /** i18n key of the reason shown when ``disabled`` (one level rule). */
  reasonKey: 'admin.dataTypes.childSelfDisabled' | 'admin.dataTypes.childHasChildDisabled' | 'admin.dataTypes.childIsChildDisabled' | null
  reason: ChildOptionReason | null
}

function primitiveProperty(field: AgentDataTypeField): CanonicalSchema {
  switch (field.type) {
    case 'enum': {
      const prop: CanonicalSchema = {
        type: 'string',
        enum: (field.enum_values ?? []).map((v) =>
          typeof v === 'string' ? v : v.value,
        ),
      }
      const described = (field.enum_values ?? []).filter(
        (v) => typeof v !== 'string' && v.description,
      )
      if (described.length > 0) {
        prop[ENUM_VALUES_KEY] = (field.enum_values ?? []).map((v) =>
          typeof v === 'string' ? { value: v, description: null } : { value: v.value, description: v.description ?? null },
        )
      }
      return prop
    }
    case 'date':
      return { type: 'string', format: 'date' }
    case 'text':
      return { type: 'string', [MULTILINE_KEY]: true }
    default:
      return { type: field.type }
  }
}

function childProperty(field: AgentDataTypeField): CanonicalSchema {
  const prop: CanonicalSchema = { type: 'object', additionalProperties: false }
  if (field.child_data_type_id) prop[CHILD_ID_KEY] = field.child_data_type_id
  if (field.child_data_type_slug) prop[CHILD_SLUG_KEY] = field.child_data_type_slug
  return prop
}

function wrapList(prop: CanonicalSchema, isList: boolean): CanonicalSchema {
  return isList ? { type: 'array', items: prop } : prop
}

/**
 * Projects the guided field list into a canonical definition (client mirror of
 * the backend ``fields_to_schema``). Child properties reference the child by id.
 */
export function fieldsToSchema(fields: AgentDataTypeField[]): CanonicalSchema {
  const properties: Record<string, CanonicalSchema> = {}
  const required: string[] = []
  for (const field of fields) {
    const name = field.name.trim()
    if (!name) continue
    const prop =
      field.type === 'child'
        ? childProperty(field)
        : primitiveProperty(field)
    properties[name] = wrapList(prop, field.is_list ?? false)
    if (field.required) required.push(name)
  }
  const schema: CanonicalSchema = {
    type: 'object',
    properties,
    additionalProperties: false,
  }
  if (required.length > 0) schema.required = required
  return schema
}

/**
 * Resolved preview rows of the guided field list: one row per field with the
 * child's structure expanded ONE level (per the one-level child rule).
 */
export function contractPreviewRows(
  fields: AgentDataTypeField[],
  dataTypesById: Map<string, AgentDataType>,
): ContractPreviewRow[] {
  return fields
    .filter((f) => f.name.trim().length > 0)
    .map((field) => {
      const child =
        field.type === 'child' && field.child_data_type_id
          ? dataTypesById.get(field.child_data_type_id)
          : undefined
      const childRows: ContractPreviewRow['childRows'] = (child?.fields ?? []).map(
        (cf) => ({
          name: cf.name,
          type: cf.is_list ? `${cf.type}[]` : cf.type,
          description: cf.description ?? '',
          required: cf.required ?? false,
          isList: cf.is_list ?? false,
        }),
      )
      return {
        name: field.name,
        description: field.description ?? '',
        type: field.type,
        required: field.required ?? false,
        isList: field.is_list ?? false,
        childTypeName: child?.name ?? field.child_data_type_slug ?? null,
        childRows,
      }
    })
}

/** Human-readable one-line summary of a canonical definition. */
export function schemaSummary(schema: CanonicalSchema | null | undefined): {
  propertyCount: number
  requiredCount: number
  listCount: number
  childIds: string[]
} {
  const properties = (schema?.properties ?? {}) as Record<string, CanonicalSchema>
  const values = Object.values(properties)
  let listCount = 0
  const childIds: string[] = []
  for (const prop of values) {
    if (prop.type === 'array') listCount += 1
    const id = prop[CHILD_ID_KEY]
    if (typeof id === 'string') childIds.push(id)
    const items = prop.items as CanonicalSchema | undefined
    if (items && typeof items[CHILD_ID_KEY] === 'string') {
      childIds.push(items[CHILD_ID_KEY] as string)
    }
  }
  const required = (schema?.required ?? []) as string[]
  return {
    propertyCount: values.length,
    requiredCount: required.length,
    listCount,
    childIds,
  }
}

/**
 * Eligibility of each registry entry as a child target for the given parent:
 * the parent itself is excluded (self-reference), entries that already carry a
 * child are excluded (one level), and entries that are themselves used as a
 * child somewhere are disabled (one level, no chains).
 */
export function childOptions(
  currentId: string | null,
  allTypes: AgentDataType[],
): ChildOption[] {
  const usedAsChild = new Set<string>()
  for (const dt of allTypes) {
    for (const ref of dt.child_references ?? []) {
      usedAsChild.add(ref.child_data_type_id)
    }
  }
  return allTypes.map((dt) => {
      const hasChild = (dt.child_reference_count ?? dt.child_references?.length ?? 0) > 0
      const isChild = usedAsChild.has(dt.id)
      const self = dt.id === currentId
      const reason: ChildOptionReason | null = self
        ? 'self'
        : hasChild
          ? 'has_child'
          : isChild
            ? 'is_child'
            : null
      return {
        id: dt.id,
        name: dt.name,
        disabled: reason !== null,
        reasonKey:
          reason === 'self'
            ? 'admin.dataTypes.childSelfDisabled'
            : reason === 'has_child'
              ? 'admin.dataTypes.childHasChildDisabled'
              : reason === 'is_child'
                ? 'admin.dataTypes.childIsChildDisabled'
                : null,
        reason,
      }
    })
}

/** Label suffix for a field in lists/tables ("string", "list of passenger", …). */
export function fieldDisplayType(field: AgentDataTypeField): string {
  return field.is_list ? `list of ${field.type}` : field.type
}
