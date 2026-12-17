import type {
  McpServerKind,
  McpServerStatus,
  McpTool,
} from '../../types'

export const TOOL_PICKER_PAGE_SIZE = 20

export type ToolPickerOwnerKind = 'mcp' | 'api' | 'system'

export interface ToolPickerOwnerSource {
  id: string
  slug: string
  name?: string | null
  kind?: McpServerKind | null
  status?: McpServerStatus | null
}

export interface PickerOwnerMetadata {
  id: string
  slug: string
  name: string
  kind: ToolPickerOwnerKind
  status: McpServerStatus | null
}

export interface PickerOwnerMaps {
  byId: Map<string, PickerOwnerMetadata>
  bySlug: Map<string, PickerOwnerMetadata>
}

export type PickerUnavailableReason = 'inactive' | 'unavailable' | 'permission' | null

export interface ToolPickerTool {
  id: string
  /** Canonical tool name (`<slug>____<operation>` or virtual tool name). */
  name: string
  originalName: string | null
  description: string | null
  serverId: string
  serverSlug: string
  serverName: string
  ownerKind: ToolPickerOwnerKind
  ownerActive: boolean
  available: boolean
  readOnly: boolean
  readOnlyCc: boolean
  unavailableReason?: PickerUnavailableReason
}

export interface ToolPickerGroup {
  /** Group identity — owning server slug. */
  id: string
  slug: string
  name: string
  kind: ToolPickerOwnerKind
  active: boolean
  tools: ToolPickerTool[]
}

export interface ToolPickerGroupHeaderRow {
  type: 'group'
  group: ToolPickerGroup
  continued: boolean
}

export interface ToolPickerToolRow {
  type: 'tool'
  group: ToolPickerGroup
  tool: ToolPickerTool
}

export type ToolPickerRow = ToolPickerGroupHeaderRow | ToolPickerToolRow

export interface PaginatedToolPickerRows {
  rows: ToolPickerRow[]
  /** Zero-based, clamped page index. */
  page: number
  totalPages: number
  totalTools: number
  startIndex: number
  endIndex: number
}

export interface PickerBoundEntry {
  id: string
  name: string
  originalName: string | null
  serverSlug: string
  serverName: string | null
  readOnly: boolean
  readOnlyCc: boolean
}

const SYSTEM_OWNER_SLUGS = new Set(['system', 'decision', 'cc'])

export function isSystemOwnerSlug(slug: string): boolean {
  return SYSTEM_OWNER_SLUGS.has(slug)
}

export function resolveOwnerKind(
  slug: string,
  explicitKind?: McpServerKind | ToolPickerOwnerKind | null,
): ToolPickerOwnerKind {
  if (explicitKind === 'api') return isSystemOwnerSlug(slug) ? 'system' : 'api'
  if (isSystemOwnerSlug(slug)) return 'system'
  if (explicitKind === 'mcp') return 'mcp'
  return 'mcp'
}

export function buildOwnerMetadata(
  mcpServers: ToolPickerOwnerSource[] = [],
  apiIntegrations: ToolPickerOwnerSource[] = [],
): PickerOwnerMaps {
  const byId = new Map<string, PickerOwnerMetadata>()
  const bySlug = new Map<string, PickerOwnerMetadata>()
  const add = (source: ToolPickerOwnerSource, defaultKind: McpServerKind) => {
    const slug = source.slug
    const kind = resolveOwnerKind(slug, source.kind ?? defaultKind)
    const meta: PickerOwnerMetadata = {
      id: source.id,
      slug,
      name: source.name || slug,
      kind,
      status: source.status ?? null,
    }
    if (source.id) byId.set(source.id, meta)
    if (slug) bySlug.set(slug, meta)
  }
  for (const server of apiIntegrations) add(server, 'api')
  for (const server of mcpServers) add(server, 'mcp')
  return { byId, bySlug }
}

function lookupOwner(
  owners: PickerOwnerMaps,
  serverId: string,
  serverSlug?: string | null,
): PickerOwnerMetadata | undefined {
  return owners.byId.get(serverId) ?? (serverSlug ? owners.bySlug.get(serverSlug) : undefined)
}

function ownerIsActive(kind: ToolPickerOwnerKind, status: McpServerStatus | null | undefined): boolean {
  if (kind === 'system') return true
  if (!status) return true
  return status === 'active'
}

/**
 * Converts a catalogue tool row (carrying owner metadata from the shared
 * registry) into the picker data model, deriving owner display name, kind and
 * active-version availability from tool fields and server/integration metadata.
 */
export function buildCataloguePickerTool(
  tool: McpTool,
  owners: PickerOwnerMaps,
): ToolPickerTool {
  const meta = lookupOwner(owners, tool.server_id, tool.server_slug)
  const slug = tool.server_slug ?? meta?.slug ?? tool.server_id
  const kind = resolveOwnerKind(slug, tool.server_kind ?? meta?.kind ?? null)
  const status = tool.server_status ?? meta?.status ?? null
  const active = ownerIsActive(kind, status)
  const flagAvailable = tool.availability !== 'unavailable'
  const available = active && flagAvailable && tool.is_active !== false
  let unavailableReason: PickerUnavailableReason = null
  if (!available) unavailableReason = !active ? 'inactive' : 'unavailable'
  return {
    id: tool.id,
    name: tool.name,
    originalName: tool.original_name ?? null,
    description: tool.description ?? null,
    serverId: tool.server_id,
    serverSlug: slug,
    serverName: tool.server_name ?? meta?.name ?? slug,
    ownerKind: kind,
    ownerActive: active,
    available,
    readOnly: false,
    readOnlyCc: false,
    unavailableReason,
  }
}

export interface BuildPickerToolsParams {
  catalogueTools: McpTool[]
  selectedIds: string[]
  boundEntries: PickerBoundEntry[]
  owners: PickerOwnerMaps
}

/**
 * Builds the picker tool list: every available catalogue tool is selectable;
 * unavailable/absent bound references stay visible (checked read-only) so
 * skill bindings are never lost. Disabled/absent API operations are not offered
 * as new options.
 */
export function buildPickerTools({
  catalogueTools,
  selectedIds,
  boundEntries,
  owners,
}: BuildPickerToolsParams): ToolPickerTool[] {
  const selectedSet = new Set(selectedIds)
  const boundById = new Map(boundEntries.map((entry) => [entry.id, entry]))
  const byId = new Map<string, ToolPickerTool>()

  for (const tool of catalogueTools) {
    const pickerTool = buildCataloguePickerTool(tool, owners)
    if (pickerTool.available) {
      byId.set(pickerTool.id, pickerTool)
      continue
    }
    if (selectedSet.has(pickerTool.id)) {
      const bound = boundById.get(pickerTool.id)
      byId.set(pickerTool.id, {
        ...pickerTool,
        readOnly: true,
        readOnlyCc: bound?.readOnlyCc ?? false,
        available: false,
        unavailableReason: pickerTool.unavailableReason ?? 'unavailable',
      })
    }
  }

  for (const id of selectedIds) {
    if (byId.has(id)) continue
    const binding = boundById.get(id)
    const slug = binding?.serverSlug ?? 'unknown'
    const meta = owners.byId.get(id) ?? owners.bySlug.get(slug)
    const kind = resolveOwnerKind(slug, meta?.kind ?? null)
    const status = meta?.status ?? null
    const active = ownerIsActive(kind, status)
    const readOnlyCc = binding?.readOnlyCc ?? slug === 'cc'
    const unavailableReason: PickerUnavailableReason = readOnlyCc
      ? 'permission'
      : !active
        ? 'inactive'
        : 'unavailable'
    byId.set(id, {
      id,
      name: binding?.name ?? id,
      originalName: binding?.originalName ?? null,
      description: null,
      serverId: meta?.id ?? slug,
      serverSlug: slug,
      serverName: binding?.serverName ?? meta?.name ?? slug,
      ownerKind: kind,
      ownerActive: active,
      available: false,
      readOnly: true,
      readOnlyCc,
      unavailableReason,
    })
  }

  return Array.from(byId.values())
}

/** Groups picker tools by owning server/integration (display name, kind, active). */
export function buildToolPickerGroups(tools: ToolPickerTool[]): ToolPickerGroup[] {
  const map = new Map<string, ToolPickerGroup>()
  for (const tool of tools) {
    const groupId = tool.serverSlug || tool.serverId
    const existing = map.get(groupId)
    if (existing) {
      existing.tools.push(tool)
      existing.active = existing.active && tool.ownerActive
    } else {
      map.set(groupId, {
        id: groupId,
        slug: tool.serverSlug,
        name: tool.serverName || tool.serverSlug,
        kind: tool.ownerKind,
        active: tool.ownerActive,
        tools: [tool],
      })
    }
  }
  return Array.from(map.values())
    .map((group) => ({
      ...group,
      tools: group.tools.slice().sort((a, b) => a.name.localeCompare(b.name)),
    }))
    .sort((a, b) => a.name.localeCompare(b.name) || a.slug.localeCompare(b.slug))
}

/**
 * Filters groups by owner ids/display names and search across tool name and
 * description. Empty groups are dropped.
 */
export function filterToolPickerGroups(
  groups: ToolPickerGroup[],
  search: string,
  ownerFilter: readonly string[] = [],
): ToolPickerGroup[] {
  const needle = search.trim().toLowerCase()
  const ownerSet = new Set(ownerFilter)
  const hasOwnerFilter = ownerSet.size > 0
  const result: ToolPickerGroup[] = []
  for (const group of groups) {
    if (
      hasOwnerFilter &&
      !ownerSet.has(group.id) &&
      !ownerSet.has(group.name) &&
      !ownerSet.has(group.slug)
    ) {
      continue
    }
    const tools = needle
      ? group.tools.filter((tool) => {
          const haystack = [tool.name, tool.originalName ?? '', tool.description ?? '']
            .join(' ')
            .toLowerCase()
          return haystack.includes(needle)
        })
      : group.tools
    if (tools.length > 0) {
      result.push({ ...group, tools })
    }
  }
  return result
}

/**
 * Flattens filtered groups into paged rows, emitting a group header at each
 * page-local group run (marked `continued` when a group spans the page break).
 */
export function paginateToolPickerRows(
  groups: ToolPickerGroup[],
  page: number,
  pageSize: number = TOOL_PICKER_PAGE_SIZE,
): PaginatedToolPickerRows {
  const flat: Array<{ group: ToolPickerGroup; tool: ToolPickerTool }> = []
  for (const group of groups) {
    for (const tool of group.tools) flat.push({ group, tool })
  }
  const totalTools = flat.length
  const safePageSize = Math.max(1, pageSize)
  const totalPages = Math.max(1, Math.ceil(totalTools / safePageSize))
  const clampedPage = Math.min(Math.max(0, page), totalPages - 1)
  const startIndex = clampedPage * safePageSize
  const endIndex = Math.min(startIndex + safePageSize, totalTools)
  const slice = flat.slice(startIndex, endIndex)
  const rows: ToolPickerRow[] = []

  let index = 0
  while (index < slice.length) {
    const currentGroup = slice[index].group
    const absoluteIndex = startIndex + index
    const continued =
      absoluteIndex > 0 && flat[absoluteIndex - 1].group.id === currentGroup.id
    rows.push({ type: 'group', group: currentGroup, continued })
    while (index < slice.length && slice[index].group.id === currentGroup.id) {
      rows.push({ type: 'tool', group: currentGroup, tool: slice[index].tool })
      index += 1
    }
  }

  return {
    rows,
    page: clampedPage,
    totalPages,
    totalTools,
    startIndex,
    endIndex,
  }
}

/**
 * Bulk select/clear within a filtered group. Only selectable (available,
 * not read-only) tools change; locked/unavailable bindings are preserved.
 */
export function toggleGroupSelection(
  tools: readonly Pick<ToolPickerTool, 'id' | 'readOnly' | 'available'>[],
  selectedIds: Iterable<string>,
  select: boolean,
): Set<string> {
  const next = new Set(selectedIds)
  for (const tool of tools) {
    if (tool.readOnly || !tool.available) continue
    if (select) next.add(tool.id)
    else next.delete(tool.id)
  }
  return next
}
