import type { TFunction } from 'i18next'
import type {
  ApiChangedOperation,
  ApiIntegrationSummary,
  ApiIntegrationVersionDetail,
  ApiIntegrationVersionSummary,
  ApiOperation,
  ApiVersionCompareResult,
} from '../../types'
import { extractErrorMessage } from '../../utils/errorUtils'

export const SLUG_PATTERN = /^[a-z0-9-]+$/
export const RESERVED_SLUGS = ['system', 'decision', 'cc']

export function slugify(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function formatDateTime(value?: string | null, fallback = '—'): string {
  if (!value) return fallback
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleString()
}

export function integrationExposedCount(integration: ApiIntegrationSummary): number {
  return (
    integration.exposed_count ??
    integration.exposed_operation_count ??
    integration.exposed_tool_count ??
    0
  )
}

export function integrationCatalogueCount(integration: ApiIntegrationSummary): number {
  return (
    integration.catalogue_count ??
    integration.operation_count ??
    integration.total_operations ??
    integration.active_version?.operation_count ??
    integration.active_version?.total_operations ??
    0
  )
}

export function integrationSessionCount(integration: ApiIntegrationSummary): number {
  return integration.session_count ?? 0
}

export function integrationActiveVersionNumber(
  integration: ApiIntegrationSummary,
): number | null {
  return (
    integration.active_version_number ??
    integration.active_version?.version_number ??
    null
  )
}

export function integrationUpdatedAt(integration: ApiIntegrationSummary): string | null {
  return (
    integration.last_updated_at ??
    integration.last_updated ??
    integration.updated_at ??
    null
  )
}

export function versionTotalCount(version: ApiIntegrationVersionSummary): number {
  return (
    version.catalogue_count ??
    version.operation_count ??
    version.total_operations ??
    version.operations?.length ??
    0
  )
}

export function versionExposedCount(version: ApiIntegrationVersionSummary): number {
  return (
    version.exposed_count ??
    version.exposed_operations ??
    version.operations?.filter((op) => op.is_selected).length ??
    0
  )
}

export function versionStatusLabel(t: TFunction, status: string): string {
  const key = `apiIntegrations.statuses.${status}`
  return t(key, { defaultValue: status })
}

export function versionStatusColor(status: string): 'success' | 'warning' | 'default' | 'error' {
  if (status === 'active') return 'success'
  if (status === 'draft') return 'warning'
  if (status === 'error') return 'error'
  return 'default'
}

export function integrationStatusColor(status: string): 'success' | 'warning' | 'default' | 'error' {
  if (status === 'active') return 'success'
  if (status === 'draft') return 'warning'
  if (status === 'error') return 'error'
  return 'default'
}

export function operationKey(op: Pick<ApiOperation, 'operation_key' | 'operation_id' | 'method' | 'path'>): string {
  return (
    op.operation_key ||
    op.operation_id ||
    `${String(op.method ?? '').toLowerCase()}:${op.path ?? ''}`
  )
}

export function operationDisplayKey(op: ApiOperation): string {
  return op.operation_id || op.operation_key || `${op.method}:${op.path}`
}

export function operationApiDescription(op: ApiOperation): string {
  const description = (op.api_description ?? '').trim()
  if (description) return description
  // Fall back to the operation summary when the spec provides no description.
  return (op.summary ?? '').trim()
}

export function operationCuratedDescription(op: ApiOperation): string {
  return (op.curated_description ?? '').trim()
}

export function operationEffectiveDescription(op: ApiOperation): string {
  const curated = (op.curated_description ?? '').trim()
  if (curated) return curated
  if (op.effective_description && op.effective_description.trim()) {
    return op.effective_description.trim()
  }
  return (op.api_description ?? '').trim() || (op.summary ?? '').trim()
}

export function countExposedOperations(operations: ApiOperation[]): number {
  return operations.filter((op) => op.is_selected).length
}

export function normalizeOperation(raw: Partial<ApiOperation> & Record<string, unknown>): ApiOperation {
  const method = String(raw.method ?? 'get').toLowerCase() as ApiOperation['method']
  const operationKeyValue =
    (raw.operation_key as string | undefined) ??
    (raw.operation_id as string | null | undefined) ??
    `${method}:${String(raw.path ?? '')}`
  const curated =
    raw.curated_description !== undefined
      ? (raw.curated_description as string | null)
      : null
  const apiDesc =
    raw.api_description !== undefined
      ? (raw.api_description as string | null)
      : ((raw.spec_description as string | null | undefined) ?? null)
  const normalized: ApiOperation = {
    id: raw.id,
    operation_key: operationKeyValue,
    operation_id: (raw.operation_id as string | null | undefined) ?? null,
    method,
    path: String(raw.path ?? ''),
    summary: (raw.summary as string | null | undefined) ?? null,
    api_description: apiDesc,
    curated_description: curated,
    input_schema:
      (raw.input_schema as Record<string, unknown> | null | undefined) ?? {},
    response_schema:
      (raw.response_schema as Record<string, unknown> | null | undefined) ?? null,
    tool_name: String(raw.tool_name ?? `${operationKeyValue}`),
    is_selected: Boolean(raw.is_selected ?? (raw.selected as boolean | undefined) ?? false),
    sync_status: raw.sync_status as ApiOperation['sync_status'],
    availability: raw.availability as string | undefined,
    editable: raw.editable as boolean | undefined,
    skill_binding_count: raw.skill_binding_count as number | undefined,
    created_at: raw.created_at as string | undefined,
    updated_at: raw.updated_at as string | undefined,
  }
  if (raw.effective_description !== undefined && raw.effective_description !== null) {
    normalized.effective_description = String(raw.effective_description)
  } else {
    normalized.effective_description =
      (curated?.trim() || apiDesc?.trim() || normalized.summary?.trim() || '') || null
  }
  return normalized
}

export function normalizeOperationList(
  raw: ReadonlyArray<Partial<ApiOperation>> | null | undefined,
): ApiOperation[] {
  if (!raw) return []
  return raw.map((item) =>
    normalizeOperation(item as unknown as Partial<ApiOperation> & Record<string, unknown>),
  )
}

export function candidateOperationsFromCompare(result: ApiVersionCompareResult): ApiOperation[] {
  const raw = result as unknown as Record<string, unknown>
  if (Array.isArray(result.candidate_operations)) {
    return normalizeOperationList(result.candidate_operations)
  }
  if (Array.isArray(result.candidate_catalogue)) {
    return normalizeOperationList(result.candidate_catalogue)
  }
  if (result.candidate_catalogue && Array.isArray(result.candidate_catalogue.operations)) {
    return normalizeOperationList(result.candidate_catalogue.operations)
  }
  if (Array.isArray(result.catalogue)) {
    return normalizeOperationList(result.catalogue)
  }
  const candidate = raw.candidate as { operations?: Partial<ApiOperation>[] } | undefined
  if (candidate && Array.isArray(candidate.operations)) {
    return normalizeOperationList(candidate.operations)
  }
  if (Array.isArray(raw.operations)) {
    return normalizeOperationList(raw.operations as Partial<ApiOperation>[])
  }
  return []
}

export interface NormalizedChangedOperation extends ApiChangedOperation {
  change_type: 'added' | 'removed' | 'modified'
  changed_facts: string[]
}

export interface NormalizedChanges {
  added: NormalizedChangedOperation[]
  removed: NormalizedChangedOperation[]
  modified: NormalizedChangedOperation[]
  counts: { added: number; removed: number; modified: number; unchanged: number }
  total: number
}

function normalizeChangedItem(
  item: ApiChangedOperation,
  changeType: 'added' | 'removed' | 'modified',
): NormalizedChangedOperation {
  const raw = item as unknown as Record<string, unknown>
  const op = (item.operation ?? null) as Partial<ApiOperation> | null
  const rawFacts =
    raw.changed_facts ?? raw.changed_fields ?? raw.facts ?? raw.changes ?? []
  const facts: string[] = Array.isArray(rawFacts)
    ? rawFacts.map(String)
    : rawFacts && typeof rawFacts === 'object'
      ? Object.keys(rawFacts as Record<string, unknown>)
      : []
  const method = String(item.method ?? op?.method ?? 'get').toLowerCase() as ApiChangedOperation['method']
  return {
    ...item,
    operation_key:
      item.operation_key ??
      (op?.operation_key as string | undefined) ??
      (item.operation_id as string | undefined) ??
      `${method}:${item.path ?? op?.path ?? ''}`,
    operation_id: item.operation_id ?? op?.operation_id ?? null,
    method,
    path: String(item.path ?? op?.path ?? ''),
    summary: item.summary ?? op?.summary ?? null,
    tool_name: item.tool_name ?? op?.tool_name ?? null,
    change_type: changeType,
    changed_facts: Array.isArray(facts) ? facts.map(String) : [],
  }
}

export function normalizeChanges(result: ApiVersionCompareResult): NormalizedChanges {
  const added: NormalizedChangedOperation[] = []
  const removed: NormalizedChangedOperation[] = []
  const modified: NormalizedChangedOperation[] = []

  const consume = (
    list: ApiChangedOperation[] | undefined,
    type: 'added' | 'removed' | 'modified',
  ) => {
    for (const item of list ?? []) {
      const bucket = type === 'added' ? added : type === 'removed' ? removed : modified
      bucket.push(normalizeChangedItem(item, type))
    }
  }
  consume(result.added, 'added')
  consume(result.removed, 'removed')
  consume(result.modified, 'modified')

  const rawResult = result as unknown as Record<string, unknown>
  const inlineChanges = Array.isArray(result.changed_operations)
    ? result.changed_operations
    : Array.isArray(rawResult.changes)
      ? (rawResult.changes as ApiChangedOperation[])
      : []
  if (added.length === 0 && removed.length === 0 && modified.length === 0 && inlineChanges.length > 0) {
    for (const item of inlineChanges) {
      const raw = item as unknown as Record<string, unknown>
      const type =
        item.change_type ??
        (raw.change as 'added' | 'removed' | 'modified' | undefined) ??
        (raw.type as 'added' | 'removed' | 'modified' | undefined) ??
        'modified'
      consume([item], type)
    }
  }

  const counts = {
    added: result.counts?.added ?? (rawResult.added_count as number | undefined) ?? added.length,
    removed: result.counts?.removed ?? (rawResult.removed_count as number | undefined) ?? removed.length,
    modified: result.counts?.modified ?? (rawResult.modified_count as number | undefined) ?? modified.length,
    unchanged: result.counts?.unchanged ?? (rawResult.unchanged_count as number | undefined) ?? 0,
  }
  const total =
    result.total_changed ??
    (rawResult.total_changed as number | undefined) ??
    counts.added + counts.removed + counts.modified
  return { added, removed, modified, counts, total }
}

const CHANGED_FACT_KEYS: Record<string, string> = {
  method: 'method',
  path: 'path',
  parameters: 'parameters',
  'request body': 'requestBody',
  request_body: 'requestBody',
  requestbody: 'requestBody',
  'response schema': 'responseSchema',
  response_schema: 'responseSchema',
  responseschema: 'responseSchema',
  summary: 'summary',
  'api description': 'apiDescription',
  api_description: 'apiDescription',
  apidescription: 'apiDescription',
  description: 'description',
  exposure: 'exposure',
  'curated description': 'curatedDescription',
  curated_description: 'curatedDescription',
};

export function changedFactLabel(t: TFunction, fact: string): string {
  const normalized = fact.trim()
  if (!normalized) return ''
  const mapped = CHANGED_FACT_KEYS[normalized.toLowerCase()] ?? normalized
  const key = `apiIntegrations.upgrade.changed.facts.${mapped}`
  return t(key, { defaultValue: normalized })
}

/** Formats structured backend warnings/issues (string or `{message, code, ...}`) for display. */
export function formatStructuredMessage(item: unknown): string {
  if (item == null) return ''
  if (typeof item === 'string') return item
  if (typeof item === 'number' || typeof item === 'boolean') return String(item)
  if (typeof item === 'object') {
    const obj = item as Record<string, unknown>
    const message =
      obj.message ?? obj.warning ?? obj.detail ?? obj.problem ?? obj.text
    const remedy = obj.remedy
    const field = obj.field
    if (typeof message === 'string' && message) {
      const prefix = typeof field === 'string' && field ? `${field}: ` : ''
      const suffix = typeof remedy === 'string' && remedy && remedy !== message ? ` ${remedy}` : ''
      return `${prefix}${message}${suffix}`
    }
    if (typeof obj.code === 'string' && obj.code) return obj.code
    return JSON.stringify(obj)
  }
  return String(item)
}

export function formatStructuredMessages(items: unknown[] | null | undefined): string[] {
  if (!items) return []
  return items.map(formatStructuredMessage).filter((msg) => msg.length > 0)
}

export function versionIsEditable(
  version: ApiIntegrationVersionSummary | ApiIntegrationVersionDetail | null | undefined,
  allVersions?: ApiIntegrationVersionSummary[],
): boolean {
  if (!version) return false
  if (typeof version.editable === 'boolean') return version.editable
  if (version.status === 'active') return true
  if (version.status !== 'draft') return false
  if (!allVersions || allVersions.length === 0) return true
  const latestDraft = allVersions
    .filter((v) => v.status === 'draft')
    .sort((a, b) => b.version_number - a.version_number)[0]
  return !latestDraft || latestDraft.id === version.id
}

export function extractErrorMessages(error: unknown, fallback: string): string[] {
  const messages: string[] = []
  if (error && typeof error === 'object') {
    const response = (error as { response?: { data?: unknown } }).response
    const data = response?.data
    if (data && typeof data === 'object') {
      const detail = (data as { detail?: unknown }).detail ?? data
      if (typeof detail === 'string' && detail) {
        return [detail]
      }
      if (detail && typeof detail === 'object') {
        const obj = detail as Record<string, unknown>
        const pushList = (value: unknown) => {
          if (!Array.isArray(value)) return
          for (const item of value) {
            const formatted = formatStructuredMessage(item)
            if (formatted) messages.push(formatted)
          }
        }
        pushList(obj.problems)
        pushList(obj.errors)
        pushList(obj.messages)
        pushList(obj.parse_errors)
        if (messages.length > 0) {
          if (typeof obj.message === 'string' && obj.message && !messages.includes(obj.message)) {
            return [obj.message, ...messages]
          }
          return messages
        }
        if (typeof obj.summary === 'string' && obj.summary) return [obj.summary]
        if (typeof obj.message === 'string' && obj.message) return [obj.message]
        if (typeof obj.error === 'string' && obj.error && obj.error !== 'validation_error') {
          return [obj.error]
        }
      }
    }
  }
  const fallbackMessage = extractErrorMessage(error, fallback)
  return [fallbackMessage || fallback]
}

export function extractErrorText(error: unknown, fallback: string): string {
  return extractErrorMessages(error, fallback).join(' ')
}

export function findEditableVersion(
  versions: ApiIntegrationVersionSummary[] | undefined,
  activeVersion?: ApiIntegrationVersionSummary | null,
): ApiIntegrationVersionSummary | null {
  if (activeVersion) return activeVersion
  if (!versions || versions.length === 0) return null
  const draft = versions
    .filter((v) => v.status === 'draft')
    .sort((a, b) => b.version_number - a.version_number)[0]
  if (draft) return draft
  return versions.slice().sort((a, b) => b.version_number - a.version_number)[0] ?? null
}
