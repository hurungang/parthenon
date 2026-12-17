import type { Page, Route } from '@playwright/test'

/**
 * Stateful in-memory mock of the API Integrations REST surface used by the
 * mocked Playwright specs. Supports the complete lifecycle exercised by the
 * UI: integration CRUD, initial import (spec → version 1), in-place exposure
 * toggling, compare/save upgrade, activation/rollback, sessions and the
 * integration lifecycle activate/deactivate endpoints.
 */

export interface MockOp {
  id: string
  operation_key: string
  operation_id: string | null
  method: string
  path: string
  summary: string | null
  api_description: string | null
  curated_description: string | null
  input_schema: Record<string, unknown>
  response_schema: Record<string, unknown> | null
  tool_name: string
  is_selected: boolean
  skill_binding_count: number
}

export interface MockVersion {
  id: string
  version_number: number
  status: 'draft' | 'active' | 'inactive'
  source_format: 'json' | 'yaml'
  spec_title: string
  spec_version: string
  base_url: string
  parse_status: 'valid' | 'valid_with_warnings'
  warnings: Array<string | Record<string, unknown>>
  content_hash: string
  base_version_id: string | null
  change_summary: Record<string, unknown> | null
  created_by_id: string
  created_by_name: string
  created_at: string
  activated_by_id: string | null
  activated_by_name: string | null
  activated_at: string | null
  operations: MockOp[]
}

export interface MockSession {
  id: string
  name: string
  description: string | null
  auth_type: string
  credential_config: Record<string, unknown> | null
  credentials_configured: boolean
  is_active: boolean
  is_default: boolean
  created_at: string
  updated_at: string
}

export interface MockIntegration {
  id: string
  name: string
  slug: string
  description: string | null
  kind: 'api'
  status: 'draft' | 'active' | 'inactive'
  base_url: string
  active_version_id: string | null
  versions: MockVersion[]
  sessions: MockSession[]
  created_at: string
  updated_at: string
}

export interface MockServerAction {
  action: 'spec-import' | 'create' | 'update' | 'delete'
  id?: string
}

export interface ApiIntegrationsMockState {
  integrations: MockIntegration[]
  forbid: boolean
  denyDelete: boolean
  idCounter: number
  calls: Array<{ method: string; path: string; body?: unknown }>
}

class MockApiError extends Error {
  status: number
  detail: Record<string, unknown>
  constructor(status: number, detail: Record<string, unknown>) {
    super(String(detail.message ?? 'error'))
    this.status = status
    this.detail = detail
  }
}

const NOW = '2026-12-01T10:00:00Z'

export function createApiIntegrationState(): ApiIntegrationsMockState {
  return { integrations: [], forbid: false, denyDelete: false, idCounter: 1, calls: [] }
}

function nextId(state: ApiIntegrationsMockState, prefix: string): string {
  const id = `${prefix}-${state.idCounter}`
  state.idCounter += 1
  return id
}

function parseSpec(
  content: string,
  slug: string,
  state: ApiIntegrationsMockState,
): {
  spec_title: string
  spec_version: string
  base_url: string
  operations: MockOp[]
  warnings: Array<string | Record<string, unknown>>
} {
  let doc: any
  try {
    doc = JSON.parse(content)
  } catch {
    throw new MockApiError(422, {
      error: 'spec_invalid',
      message: 'Specification rejected',
      problems: [
        {
          field: 'content',
          problem: 'Malformed JSON specification',
          remedy: 'Provide a valid OpenAPI 3.x JSON or YAML document.',
        },
      ],
    })
  }
  if (!doc || typeof doc !== 'object') {
    throw new MockApiError(422, {
      error: 'spec_invalid',
      message: 'Specification rejected',
      problems: [
        { field: 'content', problem: 'Specification must be an object', remedy: 'Provide an OpenAPI 3.x document.' },
      ],
    })
  }
  if (doc.swagger) {
    throw new MockApiError(422, {
      error: 'spec_invalid',
      message: 'Specification rejected',
      problems: [
        {
          field: 'openapi',
          problem: `Swagger ${doc.swagger} is not supported`,
          remedy: 'Use OpenAPI 3.x',
        },
      ],
    })
  }
  if (!doc.openapi || !String(doc.openapi).startsWith('3.')) {
    throw new MockApiError(422, {
      error: 'spec_invalid',
      message: 'Specification rejected',
      problems: [
        {
          field: 'openapi',
          problem: 'Unsupported OpenAPI version',
          remedy: 'Use OpenAPI 3.x (3.0.x or 3.1.x)',
        },
      ],
    })
  }
  const info = doc.info ?? {}
  const baseUrl = doc.servers?.[0]?.url ?? 'https://api.example.com'
  const operations: MockOp[] = []
  const paths = doc.paths ?? {}
  for (const [path, methods] of Object.entries(paths as Record<string, any>)) {
    for (const [method, op] of Object.entries((methods ?? {}) as Record<string, any>)) {
      const lower = method.toLowerCase()
      if (!['get', 'post', 'put', 'patch', 'delete', 'head', 'options'].includes(lower)) continue
      const operationId = op?.operationId ?? null
      const operationKey = operationId ?? `${lower}:${path}`
      const safeKey = String(operationKey).replace(/[^A-Za-z0-9_]+/g, '_')
      const params = Array.isArray(op?.parameters) ? op.parameters : []
      const properties: Record<string, unknown> = {}
      const required: string[] = []
      for (const param of params) {
        if (!param?.name) continue
        properties[param.name] = {
          type: param.schema?.type ?? 'string',
          ...(param.description ? { description: param.description } : {}),
        }
        if (param.required) required.push(param.name)
      }
      const bodySchema = op?.requestBody?.content?.['application/json']?.schema
      if (bodySchema) properties['body'] = bodySchema
      const inputSchema: Record<string, unknown> = { type: 'object', properties }
      if (required.length > 0) inputSchema.required = required
      operations.push({
        id: nextId(state, 'op'),
        operation_key: operationKey,
        operation_id: operationId,
        method: lower,
        path,
        summary: op?.summary ?? null,
        api_description: op?.description ?? null,
        curated_description: null,
        input_schema: inputSchema,
        response_schema: null,
        tool_name: `${slug}____${safeKey}`,
        is_selected: false,
        skill_binding_count: 0,
      })
    }
  }
  const warnings: Array<string | Record<string, unknown>> = []
  if (operations.some((op) => !op.operation_id)) {
    warnings.push({ field: 'paths', message: 'Operation is missing an operationId' })
  }
  return {
    spec_title: info.title ?? 'Untitled API',
    spec_version: info.version ?? '1.0.0',
    base_url: baseUrl,
    operations,
    warnings,
  }
}

function effectiveDescription(op: MockOp): string | null {
  const curated = (op.curated_description ?? '').trim()
  if (curated) return curated
  const api = (op.api_description ?? '').trim()
  return api || null
}

function editableVersion(integration: MockIntegration, version: MockVersion): boolean {
  if (version.status === 'active') return true
  if (version.status !== 'draft') return false
  const drafts = integration.versions
    .filter((v) => v.status === 'draft')
    .sort((a, b) => b.version_number - a.version_number)
  return drafts.length === 0 || drafts[0].id === version.id
}

function serializeVersion(integration: MockIntegration, version: MockVersion): Record<string, unknown> {
  return {
    id: version.id,
    integration_id: integration.id,
    version_number: version.version_number,
    status: version.status,
    source_format: version.source_format,
    spec_title: version.spec_title,
    spec_version: version.spec_version,
    base_url: version.base_url,
    parse_status: version.parse_status,
    parse_errors: [],
    warnings: version.warnings,
    content_hash: version.content_hash,
    base_version_id: version.base_version_id,
    change_summary: version.change_summary,
    created_by_id: version.created_by_id,
    created_by_name: version.created_by_name,
    created_at: version.created_at,
    activated_by_id: version.activated_by_id,
    activated_by_name: version.activated_by_name,
    activated_at: version.activated_at,
    catalogue_count: version.operations.length,
    exposed_count: version.operations.filter((op) => op.is_selected).length,
    editable: editableVersion(integration, version),
    is_active: integration.active_version_id === version.id && version.status === 'active',
  }
}

function serializeOperation(
  integration: MockIntegration,
  version: MockVersion,
  op: MockOp,
): Record<string, unknown> {
  const versionActive =
    version.status === 'active' && integration.active_version_id === version.id
  const isAvailable =
    versionActive && integration.status === 'active' && op.is_selected
  return {
    id: op.id,
    version_id: version.id,
    operation_key: op.operation_key,
    operation_id: op.operation_id,
    method: op.method,
    path: op.path,
    summary: op.summary,
    api_description: op.api_description,
    curated_description: op.curated_description,
    effective_description: effectiveDescription(op),
    input_schema: op.input_schema,
    response_schema: op.response_schema,
    tool_name: op.tool_name,
    is_selected: op.is_selected,
    sync_status: versionActive ? (op.is_selected ? 'active' : 'inactive') : 'pending',
    availability: isAvailable
      ? 'available'
      : versionActive
        ? 'inactive'
        : op.is_selected
          ? 'pending'
          : 'inactive',
    is_available: isAvailable,
    editable: editableVersion(integration, version),
    skill_binding_count: op.skill_binding_count,
    created_at: NOW,
    updated_at: NOW,
  }
}

function serializeSession(session: MockSession): Record<string, unknown> {
  return {
    id: session.id,
    server_id: 'server-1',
    integration_id: 'integration',
    name: session.name,
    description: session.description,
    auth_type: session.auth_type,
    credential_requirement: null,
    credential_config: session.credential_config,
    credentials_configured: session.credentials_configured,
    has_credentials: session.credentials_configured,
    is_active: session.is_active,
    is_default: session.is_default,
    usable_for_activation:
      session.auth_type === 'none' || session.credentials_configured,
    identity_subject: null,
    identity_binding: null,
    created_at: session.created_at,
    updated_at: session.updated_at,
    // NEVER serialized: credential values.
  }
}

function displayVersion(integration: MockIntegration): MockVersion | null {
  const active = integration.versions.find((v) => v.id === integration.active_version_id)
  if (active) return active
  if (integration.versions.length === 0) return null
  return integration.versions.slice().sort((a, b) => b.version_number - a.version_number)[0]
}

function serializeSummary(integration: MockIntegration): Record<string, unknown> {
  const active = integration.versions.find((v) => v.id === integration.active_version_id) ?? null
  const display = displayVersion(integration)
  const versions = integration.versions.slice().sort((a, b) => b.version_number - a.version_number)
  return {
    id: integration.id,
    name: integration.name,
    slug: integration.slug,
    description: integration.description,
    kind: 'api',
    status: integration.status,
    base_url: active?.base_url ?? integration.base_url,
    active_version_id: active?.id ?? null,
    active_version_number: active?.version_number ?? null,
    active_version: active ? serializeVersion(integration, active) : null,
    latest_version: versions[0] ? serializeVersion(integration, versions[0]) : null,
    version_count: integration.versions.length,
    exposed_count: display ? display.operations.filter((op) => op.is_selected).length : 0,
    catalogue_count: display ? display.operations.length : 0,
    session_count: integration.sessions.length,
    wizard_stage: 'review',
    created_at: integration.created_at,
    updated_at: integration.updated_at,
    last_updated_at: integration.updated_at,
  }
}

function serializeDetail(integration: MockIntegration): Record<string, unknown> {
  const display = displayVersion(integration)
  const versionsAsc = integration.versions
    .slice()
    .sort((a, b) => a.version_number - b.version_number)
  const editable = versionsAsc.find((v) => editableVersion(integration, v)) ?? display
  return {
    ...serializeSummary(integration),
    versions: versionsAsc.map((v) => serializeVersion(integration, v)),
    catalogue_version_id: display?.id ?? null,
    editable_version: editable ? serializeVersion(integration, editable) : null,
    catalogue: display
      ? display.operations.map((op) => serializeOperation(integration, display, op))
      : [],
    operations: display
      ? display.operations.map((op) => serializeOperation(integration, display, op))
      : [],
    sessions: integration.sessions.map(serializeSession),
  }
}

function operationFacts(op: MockOp): Record<string, unknown> {
  return {
    method: op.method,
    path: op.path,
    summary: op.summary,
    api_description: op.api_description,
    input_schema: op.input_schema,
    response_schema: op.response_schema,
  }
}

function diffFacts(base: MockOp, candidate: MockOp): string[] {
  const facts: string[] = []
  if (base.method !== candidate.method) facts.push('method')
  if (base.path !== candidate.path) facts.push('path')
  if (JSON.stringify(base.input_schema) !== JSON.stringify(candidate.input_schema)) {
    facts.push('parameters')
  }
  if (JSON.stringify(base.response_schema) !== JSON.stringify(candidate.response_schema)) {
    facts.push('response_schema')
  }
  if (base.summary !== candidate.summary) facts.push('summary')
  if (base.api_description !== candidate.api_description) facts.push('api_description')
  return facts
}

interface CandidateCatalogueEntry extends MockOp {
  change_type: 'added' | 'removed' | 'modified' | 'unchanged'
  changes: string[]
}

function buildComparison(
  integration: MockIntegration,
  parsed: ReturnType<typeof parseSpec>,
) {
  const active = integration.versions.find((v) => v.id === integration.active_version_id) ?? null
  const baseOps = active?.operations ?? []
  const baseByKey = new Map(baseOps.map((op) => [op.operation_key, op]))
  const candidateKeys = new Set<string>()
  const candidateCatalogue: CandidateCatalogueEntry[] = []
  const changedOperations: Array<Record<string, unknown>> = []
  const counts = {
    added: 0,
    removed: 0,
    modified: 0,
    unchanged: 0,
    changed: 0,
    total_candidate: parsed.operations.length,
    total_base: baseOps.length,
  }

  for (const parsedOp of parsed.operations) {
    candidateKeys.add(parsedOp.operation_key)
    const base = baseByKey.get(parsedOp.operation_key)
    if (!base) {
      counts.added += 1
      candidateCatalogue.push({
        ...parsedOp,
        is_selected: false,
        curated_description: null,
        change_type: 'added',
        changes: [],
      })
      changedOperations.push({
        operation_key: parsedOp.operation_key,
        change_type: 'added',
        tool_name: parsedOp.tool_name,
        method: parsedOp.method,
        path: parsedOp.path,
        summary: parsedOp.summary,
        api_description: parsedOp.api_description,
        changes: [],
      })
      continue
    }
    const changes = diffFacts(base, parsedOp)
    const changeType = changes.length > 0 ? 'modified' : 'unchanged'
    if (changeType === 'modified') counts.modified += 1
    else counts.unchanged += 1
    candidateCatalogue.push({
      ...parsedOp,
      // Stable tool identity + copy-forward curation for matching operations.
      tool_name: base.tool_name,
      is_selected: base.is_selected,
      curated_description: base.curated_description,
      skill_binding_count: base.skill_binding_count,
      change_type: changeType,
      changes,
    })
    if (changeType === 'modified') {
      changedOperations.push({
        operation_key: parsedOp.operation_key,
        change_type: 'modified',
        tool_name: base.tool_name,
        method: parsedOp.method,
        path: parsedOp.path,
        summary: parsedOp.summary,
        api_description: parsedOp.api_description,
        changes,
      })
    }
  }

  for (const baseOp of baseOps) {
    if (candidateKeys.has(baseOp.operation_key)) continue
    counts.removed += 1
    changedOperations.push({
      operation_key: baseOp.operation_key,
      change_type: 'removed',
      tool_name: baseOp.tool_name,
      method: baseOp.method,
      path: baseOp.path,
      summary: baseOp.summary,
      api_description: baseOp.api_description,
      changes: [],
    })
  }
  counts.changed = counts.added + counts.removed + counts.modified
  return { active, candidateCatalogue, changedOperations, counts }
}

function makeErrorDetail(err: MockApiError): Record<string, unknown> {
  if (err.status === 403) {
    return {
      detail: {
        detail: String(err.detail.message ?? 'Permission denied'),
        required_permission: {
          resource_type: 'integration::api_integration',
          action: 'manage',
        },
      },
    }
  }
  return err.detail
}

async function fulfillJson(route: Route, status: number, body: unknown) {
  await route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function handleRequest(
  state: ApiIntegrationsMockState,
  route: Route,
): Promise<void> {
  const request = route.request()
  const method = request.method()
  const url = new URL(request.url())
  const path = url.pathname.replace(/^\/api\/v1/, '')
  let body: any = undefined
  if (method !== 'GET' && method !== 'DELETE') {
    try {
      body = request.postDataJSON()
    } catch {
      body = undefined
    }
  }
  state.calls.push({ method, path, body })

  if (state.forbid || (state.denyDelete && method === 'DELETE')) {
    await fulfillJson(route, 403, {
      detail: {
        detail: 'Missing permission',
        required_permission: {
          resource_type: 'integration::api_integration',
          action: 'manage',
        },
      },
    })
    return
  }

  try {
    // ── Collection & create ────────────────────────────────────────────────
    if (path === '/api-integrations' && method === 'GET') {
      const limit = Number(url.searchParams.get('limit') ?? 50)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      await fulfillJson(
        route,
        200,
        state.integrations.slice(offset, offset + limit).map(serializeSummary),
      )
      return
    }
    if (path === '/api-integrations' && method === 'POST') {
      const now = NOW
      const integration: MockIntegration = {
        id: nextId(state, 'int'),
        name: body?.name ?? 'Untitled',
        slug: body?.slug ?? 'untitled',
        description: body?.description ?? null,
        kind: 'api',
        status: 'draft',
        base_url: '',
        active_version_id: null,
        versions: [],
        sessions: [],
        created_at: now,
        updated_at: now,
      }
      state.integrations.push(integration)
      await fulfillJson(route, 201, serializeDetail(integration))
      return
    }

    if (path === '/api-integrations/spec-fetch' && method === 'POST') {
      const url = String(body?.url ?? '')
      if (!/^https?:\/\//.test(url)) {
        throw new MockApiError(422, {
          error: 'invalid_url',
          message: 'The specification URL must be an absolute http:// or https:// URL.',
        })
      }
      await fulfillJson(route, 200, {
        content: SPEC_V1,
        source_url: url,
        source_format: 'json',
      })
      return
    }
    const integrationMatch = path.match(/^\/api-integrations\/([^/]+)(\/.*)?$/)
    if (!integrationMatch) throw new MockApiError(404, { detail: 'Not found' })
    const integrationId = integrationMatch[1]
    const rest = integrationMatch[2] ?? ''
    const integration = state.integrations.find((i) => i.id === integrationId)
    if (!integration) throw new MockApiError(404, { detail: 'Integration not found' })

    // ── Detail / update / delete ──────────────────────────────────────────
    if (rest === '' && method === 'GET') {
      await fulfillJson(route, 200, serializeDetail(integration))
      return
    }
    if (rest === '' && method === 'PUT') {
      if (typeof body?.name === 'string') integration.name = body.name
      if (typeof body?.slug === 'string' && integration.status === 'draft') {
        integration.slug = body.slug
      }
      if ('description' in (body ?? {})) integration.description = body.description ?? null
      integration.updated_at = NOW
      await fulfillJson(route, 200, serializeDetail(integration))
      return
    }
    if (rest === '' && method === 'DELETE') {
      state.integrations = state.integrations.filter((i) => i.id !== integrationId)
      await route.fulfill({ status: 204, body: '' })
      return
    }

    // ── Initial spec import ───────────────────────────────────────────────
    if (rest === '/spec-imports' && method === 'POST') {
      const content = String(body?.content ?? body?.spec_content ?? '')
      const parsed = parseSpec(content, integration.slug, state)
      const version: MockVersion = {
        id: nextId(state, 'ver'),
        version_number: 1,
        status: 'draft',
        source_format: 'json',
        spec_title: parsed.spec_title,
        spec_version: parsed.spec_version,
        base_url: parsed.base_url,
        parse_status: parsed.warnings.length > 0 ? 'valid_with_warnings' : 'valid',
        warnings: parsed.warnings,
        content_hash: `hash-${parsed.spec_version}`,
        base_version_id: null,
        change_summary: null,
        created_by_id: 'user-1',
        created_by_name: 'E2E Admin',
        created_at: NOW,
        activated_by_id: null,
        activated_by_name: null,
        activated_at: null,
        operations: parsed.operations,
      }
      integration.versions = [version]
      integration.base_url = parsed.base_url
      integration.updated_at = NOW
      const summary = serializeVersion(integration, version)
      await fulfillJson(route, 201, {
        integration_id: integration.id,
        version: summary,
        created_version: summary,
        catalogue: parsed.operations.map((op) =>
          serializeOperation(integration, version, op),
        ),
        warnings: parsed.warnings,
        parse_status: version.parse_status,
        catalogue_count: parsed.operations.length,
        exposed_count: 0,
        spec_title: parsed.spec_title,
        spec_version: parsed.spec_version,
        base_url: parsed.base_url,
      })
      return
    }

    // ── Integration lifecycle ─────────────────────────────────────────────
    if (rest === '/activate' && method === 'POST') {
      const editable =
        integration.versions.find((v) => editableVersion(integration, v)) ??
        displayVersion(integration)
      if (!editable) {
        throw new MockApiError(422, {
          error: 'activation_prerequisite_failed',
          message: 'No version available to activate',
          problems: [],
        })
      }
      if (editable.operations.filter((op) => op.is_selected).length === 0) {
        await fulfillJson(route, 200, {
          integration_id: integration.id,
          status: integration.status,
          errors: ['Select at least one operation to expose as a tool.'],
        })
        return
      }
      for (const version of integration.versions) {
        if (version.id === editable.id) {
          version.status = 'active'
          version.activated_by_id = 'user-1'
          version.activated_by_name = 'E2E Admin'
          version.activated_at = NOW
        } else if (version.status === 'active') {
          version.status = 'inactive'
        }
      }
      integration.active_version_id = editable.id
      integration.status = 'active'
      integration.base_url = editable.base_url
      integration.updated_at = NOW
      await fulfillJson(route, 200, {
        integration_id: integration.id,
        status: 'active',
        active_version_id: editable.id,
        active_version_number: editable.version_number,
        active_version: serializeVersion(integration, editable),
        exposed_count: editable.operations.filter((op) => op.is_selected).length,
        hidden_tool_count: 0,
        message: 'Integration activated.',
      })
      return
    }
    if (rest === '/deactivate' && method === 'POST') {
      integration.status = 'inactive'
      integration.updated_at = NOW
      await fulfillJson(route, 200, {
        integration_id: integration.id,
        status: 'inactive',
        active_version_id: integration.active_version_id,
        message: 'Integration deactivated.',
      })
      return
    }

    // ── Versions collection / compare / save ──────────────────────────────
    if (rest === '/versions' && method === 'GET') {
      await fulfillJson(
        route,
        200,
        integration.versions
          .slice()
          .sort((a, b) => a.version_number - b.version_number)
          .map((v) => serializeVersion(integration, v)),
      )
      return
    }
    if (rest === '/versions/compare' && method === 'POST') {
      const content = String(body?.content ?? body?.spec_content ?? '')
      const parsed = parseSpec(content, integration.slug, state)
      const comparison = buildComparison(integration, parsed)
      await fulfillJson(route, 200, {
        base_version_id: comparison.active?.id ?? null,
        base_version_number: comparison.active?.version_number ?? null,
        candidate: {
          source_format: 'json',
          spec_title: parsed.spec_title,
          spec_version: parsed.spec_version,
          base_url: parsed.base_url,
          content_hash: `hash-${parsed.spec_version}`,
          parse_status: parsed.warnings.length > 0 ? 'valid_with_warnings' : 'valid',
          warnings: parsed.warnings,
        },
        warnings: parsed.warnings,
        changed_operations: comparison.changedOperations,
        counts: comparison.counts,
        candidate_catalogue: comparison.candidateCatalogue,
      })
      return
    }
    if (rest === '/versions' && method === 'POST') {
      const content = String(body?.content ?? body?.spec_content ?? '')
      const parsed = parseSpec(content, integration.slug, state)
      const comparison = buildComparison(integration, parsed)
      const updates = Array.isArray(body?.operations) ? body.operations : []
      let curationChanged = false
      const updateByKey = new Map<string, any>()
      for (const item of updates) {
        if (item?.operation_key != null) updateByKey.set(String(item.operation_key), item)
      }
      const baseByKey = new Map(
        (comparison.active?.operations ?? []).map((op) => [op.operation_key, op]),
      )
      const candidateOps: MockOp[] = comparison.candidateCatalogue.map((entry) => {
        const override = updateByKey.get(entry.operation_key)
        const isSelected =
          override && typeof override.is_selected === 'boolean'
            ? override.is_selected
            : entry.is_selected
        const curated =
          override && 'curated_description' in override
            ? (override.curated_description ?? null)
            : entry.curated_description
        const baseOp = baseByKey.get(entry.operation_key)
        if (baseOp) {
          if (baseOp.is_selected !== isSelected) curationChanged = true
          if ((baseOp.curated_description ?? null) !== (curated ?? null)) {
            curationChanged = true
          }
        } else if (isSelected) {
          curationChanged = true
        }
        return {
          id: entry.id ?? nextId(state, 'op'),
          operation_key: entry.operation_key,
          operation_id: entry.operation_id,
          method: entry.method,
          path: entry.path,
          summary: entry.summary,
          api_description: entry.api_description,
          curated_description: curated ?? null,
          input_schema: entry.input_schema,
          response_schema: entry.response_schema,
          tool_name: entry.tool_name,
          is_selected: isSelected,
          skill_binding_count: entry.skill_binding_count ?? 0,
        }
      })
      const changed = comparison.counts.changed > 0 || curationChanged
      if (!changed) {
        await fulfillJson(route, 200, {
          changed: false,
          message: 'No changes',
          version: null,
          base_version_id: comparison.active?.id ?? null,
          change_summary: null,
          counts: comparison.counts,
          warnings: parsed.warnings,
        })
        return
      }
      if (integration.versions.length === 0) {
        throw new MockApiError(422, {
          error: 'no_base_version',
          message: 'No active version to base the upgrade on',
          problems: [],
        })
      }
      const nextNumber =
        Math.max(...integration.versions.map((v) => v.version_number)) + 1
      const changeSummary = {
        counts: comparison.counts,
        changed_operations: comparison.changedOperations.map((item) => ({
          operation_key: item.operation_key,
          change_type: item.change_type,
          changes: item.changes,
        })),
        added: comparison.changedOperations
          .filter((item) => item.change_type === 'added')
          .map((item) => item.operation_key),
        removed: comparison.changedOperations
          .filter((item) => item.change_type === 'removed')
          .map((item) => item.operation_key),
        modified: comparison.changedOperations
          .filter((item) => item.change_type === 'modified')
          .map((item) => item.operation_key),
      }
      const newVersion: MockVersion = {
        id: nextId(state, 'ver'),
        version_number: nextNumber,
        status: 'draft',
        source_format: 'json',
        spec_title: parsed.spec_title,
        spec_version: parsed.spec_version,
        base_url: parsed.base_url,
        parse_status: parsed.warnings.length > 0 ? 'valid_with_warnings' : 'valid',
        warnings: parsed.warnings,
        content_hash: `hash-${parsed.spec_version}`,
        base_version_id: comparison.active?.id ?? null,
        change_summary: changeSummary,
        created_by_id: 'user-1',
        created_by_name: 'E2E Admin',
        created_at: NOW,
        activated_by_id: null,
        activated_by_name: null,
        activated_at: null,
        operations: candidateOps,
      }
      integration.versions.push(newVersion)
      integration.updated_at = NOW
      await fulfillJson(route, 200, {
        changed: true,
        message: 'Version created.',
        version: serializeVersion(integration, newVersion),
        base_version_id: comparison.active?.id ?? null,
        change_summary: changeSummary,
        counts: comparison.counts,
        warnings: parsed.warnings,
      })
      return
    }

    const versionMatch = rest.match(/^\/versions\/([^/]+)(\/.*)?$/)
    if (versionMatch) {
      const version = integration.versions.find((v) => v.id === versionMatch[1])
      if (!version) throw new MockApiError(404, { detail: 'Version not found' })
      const versionRest = versionMatch[2] ?? ''

      if (versionRest === '' && method === 'GET') {
        const summary = serializeVersion(integration, version)
        await fulfillJson(route, 200, {
          ...summary,
          operations: version.operations.map((op) =>
            serializeOperation(integration, version, op),
          ),
        })
        return
      }
      if (versionRest === '/operations' && method === 'PUT') {
        const updates = Array.isArray(body?.operations) ? body.operations : []
        for (const update of updates) {
          const op = version.operations.find(
            (candidate) => candidate.operation_key === update.operation_key,
          )
          if (!op) continue
          if (typeof update.is_selected === 'boolean') op.is_selected = update.is_selected
          if ('curated_description' in update) {
            op.curated_description = update.curated_description ?? null
          }
        }
        integration.updated_at = NOW
        await fulfillJson(route, 200, {
          version_id: version.id,
          version_number: version.version_number,
          version_status: version.status,
          editable: editableVersion(integration, version),
          is_active: integration.active_version_id === version.id,
          is_live:
            integration.active_version_id === version.id && integration.status === 'active',
          server_status: integration.status,
          exposed_count: version.operations.filter((op) => op.is_selected).length,
          catalogue_count: version.operations.length,
          updated: updates,
          operations: version.operations.map((op) =>
            serializeOperation(integration, version, op),
          ),
        })
        return
      }
      if (versionRest === '/operations/test' && method === 'POST') {
        const op = version.operations.find(
          (candidate) => candidate.operation_key === body?.operation_key,
        )
        if (!op) throw new MockApiError(404, { detail: 'Operation not found' })
        const session =
          integration.sessions.find((candidate) => candidate.id === body?.session_id) ??
          integration.sessions.find((candidate) => candidate.is_default) ??
          integration.sessions[0]
        if (!session) {
          await fulfillJson(route, 200, {
            success: false,
            result: null,
            error: 'No active session found for this API integration.',
            raw_response: null,
          })
          return
        }
        const result = {
          ok: true,
          tool: op.operation_key,
          input: body?.tool_input ?? {},
        }
        await fulfillJson(route, 200, {
          success: true,
          result,
          error: null,
          raw_response: result,
        })
        return
      }
      if (versionRest === '/activate' && method === 'POST') {
        const previous =
          integration.versions.find((v) => v.id === integration.active_version_id) ?? null
        for (const candidate of integration.versions) {
          if (candidate.id === version.id) {
            candidate.status = 'active'
            candidate.activated_by_id = 'user-1'
            candidate.activated_by_name = 'E2E Admin'
            candidate.activated_at = NOW
          } else if (candidate.status === 'active') {
            candidate.status = 'inactive'
          }
        }
        integration.active_version_id = version.id
        integration.status = 'active'
        integration.base_url = version.base_url
        integration.updated_at = NOW
        await fulfillJson(route, 200, {
          integration_id: integration.id,
          active_version_id: version.id,
          active_version_number: version.version_number,
          activated_version: serializeVersion(integration, version),
          demoted_version: previous
            ? serializeVersion(integration, previous)
            : null,
          integration_status: 'active',
          exposed_count: version.operations.filter((op) => op.is_selected).length,
          catalogue_count: version.operations.length,
          tool_count: version.operations.filter((op) => op.is_selected).length,
          message: 'Version activated.',
        })
        return
      }
      if (versionRest === '/discard' && method === 'POST') {
        integration.versions = integration.versions.filter((v) => v.id !== version.id)
        await fulfillJson(route, 200, {
          discarded_version_id: version.id,
          version_number: version.version_number,
          message: 'Version discarded.',
        })
        return
      }
    }

    // ── Sessions ──────────────────────────────────────────────────────────
    if (rest === '/sessions' && method === 'GET') {
      await fulfillJson(route, 200, integration.sessions.map(serializeSession))
      return
    }
    if (rest === '/sessions' && method === 'POST') {
      const credentials = body?.credentials ?? null
      const supplied =
        credentials != null &&
        Object.values(credentials).some(
          (value) => typeof value === 'string' && value.trim().length > 0,
        )
      const authType = String(body?.auth_type ?? 'api_key')
      const isDefaultRequested =
        body?.is_default === true || integration.sessions.length === 0
      if (isDefaultRequested) {
        for (const existing of integration.sessions) existing.is_default = false
      }
      const session: MockSession = {
        id: nextId(state, 'sess'),
        name: body?.name ?? 'Session',
        description: body?.description ?? null,
        auth_type: authType,
        credential_config: body?.credential_config ?? null,
        credentials_configured:
          authType === 'none' ? false : supplied || Boolean(body?.credentials_configured),
        is_active: body?.is_active !== false,
        is_default: isDefaultRequested,
        created_at: NOW,
        updated_at: NOW,
      }
      integration.sessions.push(session)
      await fulfillJson(route, 201, serializeSession(session))
      return
    }
    const sessionMatch = rest.match(/^\/sessions\/([^/]+)$/)
    if (sessionMatch) {
      const session = integration.sessions.find((s) => s.id === sessionMatch[1])
      if (!session) throw new MockApiError(404, { detail: 'Session not found' })
      if (method === 'PUT') {
        if (typeof body?.name === 'string') session.name = body.name
        if ('description' in (body ?? {})) session.description = body.description ?? null
        if (typeof body?.auth_type === 'string') session.auth_type = body.auth_type
        if ('credential_config' in (body ?? {})) {
          session.credential_config = body.credential_config ?? null
        }
        if (typeof body?.is_active === 'boolean') session.is_active = body.is_active
        if (body?.is_default === true) {
          for (const existing of integration.sessions) existing.is_default = false
          session.is_default = true
        }
        if (body?.is_default === false) session.is_default = false
        if (body?.credentials != null) {
          const hasSecret = Object.values(body.credentials).some(
            (value) => typeof value === 'string' && value.trim().length > 0,
          )
          if (hasSecret) session.credentials_configured = true
        }
        session.updated_at = NOW
        await fulfillJson(route, 200, serializeSession(session))
        return
      }
      if (method === 'DELETE') {
        integration.sessions = integration.sessions.filter((s) => s.id !== session.id)
        await route.fulfill({ status: 204, body: '' })
        return
      }
    }

    throw new MockApiError(404, { detail: `Unhandled route ${method} ${path}` })
  } catch (err) {
    if (err instanceof MockApiError) {
      await fulfillJson(route, err.status, makeErrorDetail(err))
      return
    }
    await fulfillJson(route, 500, {
      detail: { error: 'mock_error', message: String((err as Error).message) },
    })
  }
}

export async function installApiIntegrationsMock(
  page: Page,
  state: ApiIntegrationsMockState,
): Promise<void> {
  await page.route('http://localhost:8000/api/v1/api-integrations**', (route) =>
    handleRequest(state, route),
  )
}

export function addMockIntegration(
  state: ApiIntegrationsMockState,
  overrides: Partial<MockIntegration> & { name: string; slug: string },
): MockIntegration {
  const integration: MockIntegration = {
    id: overrides.id ?? nextId(state, 'int'),
    name: overrides.name,
    slug: overrides.slug,
    description: overrides.description ?? null,
    kind: 'api',
    status: overrides.status ?? 'draft',
    base_url: overrides.base_url ?? '',
    active_version_id: overrides.active_version_id ?? null,
    versions: overrides.versions ?? [],
    sessions: overrides.sessions ?? [],
    created_at: NOW,
    updated_at: NOW,
  }
  state.integrations.push(integration)
  return integration
}

export function addMockVersion(
  state: ApiIntegrationsMockState,
  integration: MockIntegration,
  options: {
    versionNumber?: number
    status?: MockVersion['status']
    spec_title?: string
    spec_version?: string
    base_url?: string
    operations?: Partial<MockOp>[]
    spec?: string
    selectKeys?: string[]
    curatedDescriptions?: Record<string, string>
    skillBindingCounts?: Record<string, number>
  },
): MockVersion {
  let ops: MockOp[]
  if (options.spec) {
    const parsed = parseSpec(options.spec, integration.slug, state)
    ops = parsed.operations
  } else {
    ops = []
  }
  for (const override of options.operations ?? []) {
    const key = override.operation_key ?? `op-${ops.length}`
    const existing = ops.find((op) => op.operation_key === key)
    const base: MockOp = {
      id: override.id ?? nextId(state, 'op'),
      operation_key: key,
      operation_id: override.operation_id ?? key,
      method: override.method ?? 'get',
      path: override.path ?? `/${key}`,
      summary: override.summary ?? key,
      api_description: override.api_description ?? null,
      curated_description: override.curated_description ?? null,
      input_schema: override.input_schema ?? { type: 'object', properties: {} },
      response_schema: override.response_schema ?? null,
      tool_name: override.tool_name ?? `${integration.slug}____${key}`,
      is_selected: override.is_selected ?? false,
      skill_binding_count: override.skill_binding_count ?? 0,
    }
    if (existing) Object.assign(existing, base)
    else ops.push(base)
  }
  for (const key of options.selectKeys ?? []) {
    const op = ops.find((candidate) => candidate.operation_key === key)
    if (op) op.is_selected = true
  }
  for (const [key, description] of Object.entries(options.curatedDescriptions ?? {})) {
    const op = ops.find((candidate) => candidate.operation_key === key)
    if (op) op.curated_description = description
  }
  for (const [key, count] of Object.entries(options.skillBindingCounts ?? {})) {
    const op = ops.find((candidate) => candidate.operation_key === key)
    if (op) op.skill_binding_count = count
  }
  const versionNumber =
    options.versionNumber ??
    (integration.versions.length > 0
      ? Math.max(...integration.versions.map((v) => v.version_number)) + 1
      : 1)
  const version: MockVersion = {
    id: nextId(state, 'ver'),
    version_number: versionNumber,
    status: options.status ?? 'draft',
    source_format: 'json',
    spec_title: options.spec_title ?? 'Zendesk API',
    spec_version: options.spec_version ?? '1.0.0',
    base_url: options.base_url ?? 'https://api.example.com',
    parse_status: 'valid',
    warnings: [],
    content_hash: `hash-${versionNumber}`,
    base_version_id: null,
    change_summary: null,
    created_by_id: 'user-1',
    created_by_name: 'E2E Admin',
    created_at: NOW,
    activated_by_id: options.status === 'active' ? 'user-1' : null,
    activated_by_name: options.status === 'active' ? 'E2E Admin' : null,
    activated_at: options.status === 'active' ? NOW : null,
    operations: ops,
  }
  integration.versions.push(version)
  if (version.status === 'active') {
    integration.active_version_id = version.id
    integration.base_url = version.base_url
  }
  return version
}

export function addMockSession(
  integration: MockIntegration,
  overrides: Partial<MockSession> & { name: string },
  state: ApiIntegrationsMockState,
): MockSession {
  const session: MockSession = {
    id: overrides.id ?? nextId(state, 'sess'),
    name: overrides.name,
    description: overrides.description ?? null,
    auth_type: overrides.auth_type ?? 'api_key',
    credential_config: overrides.credential_config ?? { in: 'header', name: 'X-API-Key' },
    credentials_configured: overrides.credentials_configured ?? true,
    is_active: overrides.is_active ?? true,
    is_default: overrides.is_default ?? integration.sessions.length === 0,
    created_at: NOW,
    updated_at: NOW,
  }
  if (session.is_default) {
    for (const existing of integration.sessions) existing.is_default = false
  }
  integration.sessions.push(session)
  return session
}
