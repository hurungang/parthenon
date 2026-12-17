/**
 * Pure helpers for the optimised Skill tool picker — S76–S81, S96.
 */
import { describe, it, expect } from 'vitest'
import {
  TOOL_PICKER_PAGE_SIZE,
  buildCataloguePickerTool,
  buildOwnerMetadata,
  buildPickerTools,
  buildToolPickerGroups,
  filterToolPickerGroups,
  isSystemOwnerSlug,
  paginateToolPickerRows,
  resolveOwnerKind,
  toggleGroupSelection,
  type PickerBoundEntry,
  type ToolPickerTool,
} from '../components/agents/skillToolPickerModel'
import type { McpTool } from '../types'

function makeTool(overrides: Partial<McpTool> & { id: string; name: string; server_id: string }): McpTool {
  return {
    original_name: overrides.name.split('____').pop() ?? overrides.name,
    description: null,
    input_schema: {},
    is_active: true,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

let nextId = 0
function makePickerTool(overrides: Partial<ToolPickerTool> & { id?: string; name?: string } = {}): ToolPickerTool {
  nextId += 1
  const name = overrides.name ?? `tool_${nextId}`
  return {
    id: overrides.id ?? `t-${nextId}`,
    name,
    originalName: name.split('____').pop() ?? name,
    description: null,
    serverId: 'srv-1',
    serverSlug: 'internal-tools',
    serverName: 'Internal Tools',
    ownerKind: 'mcp',
    ownerActive: true,
    available: true,
    readOnly: false,
    readOnlyCc: false,
    ...overrides,
  }
}

describe('skillToolPickerModel — owner metadata', () => {
  it('resolves owner kinds (api / mcp / system) and display names', () => {
    expect(isSystemOwnerSlug('cc')).toBe(true)
    expect(isSystemOwnerSlug('system')).toBe(true)
    expect(isSystemOwnerSlug('zendesk')).toBe(false)
    expect(resolveOwnerKind('zendesk', 'api')).toBe('api')
    expect(resolveOwnerKind('internal-tools', 'mcp')).toBe('mcp')
    expect(resolveOwnerKind('zendesk', null)).toBe('mcp')
    expect(resolveOwnerKind('cc', 'api')).toBe('system')

    const owners = buildOwnerMetadata(
      [{ id: 'mcp-1', slug: 'github', name: 'GitHub' }],
      [
        {
          id: 'api-1',
          slug: 'zendesk',
          name: 'Zendesk Support',
          kind: 'api',
          status: 'active',
        },
        { id: 'api-2', slug: '', name: null, kind: 'api', status: 'inactive' },
      ],
    )
    expect(owners.byId.get('api-1')).toMatchObject({
      name: 'Zendesk Support',
      kind: 'api',
      status: 'active',
    })
    expect(owners.byId.get('mcp-1')).toMatchObject({ name: 'GitHub', kind: 'mcp' })
    expect(owners.bySlug.get('zendesk')?.kind).toBe('api')
    // Display name falls back to the slug when absent.
    expect(owners.byId.get('api-2')?.name).toBe('')
    expect(owners.bySlug.get('zendesk')?.id).toBe('api-1')
  })
})

describe('skillToolPickerModel — catalogue conversion', () => {
  it('derives owner display name, kind and active-version availability for each tool', () => {
    const owners = buildOwnerMetadata(
      [{ id: 'mcp-1', slug: 'github', name: 'GitHub', status: 'active' }],
      [{ id: 'api-1', slug: 'zendesk', name: 'Zendesk Support', kind: 'api', status: 'active' }],
    )

    const apiTool = buildCataloguePickerTool(
      makeTool({
        id: 't-api',
        name: 'zendesk____list_tickets',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'active',
        availability: 'available',
        description: 'Lists tickets',
      }),
      owners,
    )
    expect(apiTool).toMatchObject({
      id: 't-api',
      serverName: 'Zendesk Support',
      ownerKind: 'api',
      ownerActive: true,
      available: true,
      unavailableReason: null,
      description: 'Lists tickets',
    })

    // Unavailable operation in an active version is not a selectable option.
    const unavailable = buildCataloguePickerTool(
      makeTool({
        id: 't-disabled',
        name: 'zendesk____delete_ticket',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'active',
        availability: 'unavailable',
      }),
      owners,
    )
    expect(unavailable.available).toBe(false)
    expect(unavailable.unavailableReason).toBe('unavailable')

    // Inactive owning integration -> reason inactive.
    const inactiveOwner = buildCataloguePickerTool(
      makeTool({
        id: 't-inactive',
        name: 'zendesk____inactive',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'inactive',
        availability: 'available',
      }),
      owners,
    )
    expect(inactiveOwner.available).toBe(false)
    expect(inactiveOwner.ownerActive).toBe(false)
    expect(inactiveOwner.unavailableReason).toBe('inactive')
  })

  it('keeps unavailable/absent bound references visible as checked read-only entries', () => {
    const owners = buildOwnerMetadata(
      [{ id: 'mcp-1', slug: 'github', name: 'GitHub', status: 'active' }],
      [{ id: 'api-1', slug: 'zendesk', name: 'Zendesk Support', kind: 'api', status: 'active' }],
    )
    const catalogue: McpTool[] = [
      makeTool({
        id: 't-available',
        name: 'github____list_issues',
        server_id: 'mcp-1',
        server_slug: 'github',
        server_name: 'GitHub',
      }),
      makeTool({
        id: 't-disabled',
        name: 'zendesk____delete_ticket',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'active',
        availability: 'unavailable',
        description: 'Deletes a ticket',
      }),
      makeTool({
        id: 't-unselected-disabled',
        name: 'zendesk____bulk_delete',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'active',
        availability: 'unavailable',
      }),
    ]
    const boundEntries: PickerBoundEntry[] = [
      {
        id: 't-disabled',
        name: 'zendesk____delete_ticket',
        originalName: 'delete_ticket',
        serverSlug: 'zendesk',
        serverName: 'Zendesk Support',
        readOnly: false,
        readOnlyCc: false,
      },
      {
        id: 't-absent',
        name: 'zendesk____absent_op',
        originalName: 'absent_op',
        serverSlug: 'zendesk',
        serverName: 'Zendesk Support',
        readOnly: false,
        readOnlyCc: false,
      },
      {
        id: 't-cc',
        name: 'cc____create_skill',
        originalName: 'create_skill',
        serverSlug: 'cc',
        serverName: 'Control Center',
        readOnly: true,
        readOnlyCc: true,
      },
    ]

    const tools = buildPickerTools({
      catalogueTools: catalogue,
      selectedIds: ['t-available', 't-disabled', 't-absent', 't-cc'],
      boundEntries,
      owners,
    })
    const byId = new Map(tools.map((tool) => [tool.id, tool]))

    // Selectable catalogue tool
    expect(byId.get('t-available')).toMatchObject({ available: true, readOnly: false })
    // Disabled operation bound to the skill stays visible, checked read-only, with description.
    expect(byId.get('t-disabled')).toMatchObject({
      available: false,
      readOnly: true,
      unavailableReason: 'unavailable',
      description: 'Deletes a ticket',
    })
    // Not selectable when not selected (does not appear as a new option).
    expect(byId.has('t-unselected-disabled')).toBe(false)
    // Absent bound reference preserved from binding payload.
    expect(byId.get('t-absent')).toMatchObject({
      available: false,
      readOnly: true,
      serverSlug: 'zendesk',
      serverName: 'Zendesk Support',
    })
    // Locked cc dependency is pinned read-only with reason permission.
    expect(byId.get('t-cc')).toMatchObject({
      available: false,
      readOnly: true,
      readOnlyCc: true,
      ownerKind: 'system',
      unavailableReason: 'permission',
    })

    // Re-enabling the active operation makes it selectable again without losing the binding.
    const refreshed = buildPickerTools({
      catalogueTools: [
        ...catalogue.filter((t) => t.id !== 't-disabled'),
        makeTool({
          id: 't-disabled',
          name: 'zendesk____delete_ticket',
          server_id: 'api-1',
          server_slug: 'zendesk',
          server_kind: 'api',
          server_status: 'active',
          availability: 'available',
          description: 'Deletes a ticket',
        }),
      ],
      selectedIds: ['t-disabled'],
      boundEntries,
      owners,
    })
    expect(refreshed.find((tool) => tool.id === 't-disabled')).toMatchObject({
      available: true,
      readOnly: false,
    })
  })
})

describe('skillToolPickerModel — grouping & filtering', () => {
  const zendeskTool = makePickerTool({
    id: 'z1',
    name: 'zendesk____list_tickets',
    description: 'Lists support tickets',
    serverId: 'api-1',
    serverSlug: 'zendesk',
    serverName: 'Zendesk Support',
    ownerKind: 'api',
  })
  const zendeskTool2 = makePickerTool({
    id: 'z2',
    name: 'zendesk____create_ticket',
    description: null,
    serverId: 'api-1',
    serverSlug: 'zendesk',
    serverName: 'Zendesk Support',
    ownerKind: 'api',
  })
  const githubTool = makePickerTool({
    id: 'g1',
    name: 'github____create_issue',
    description: 'Creates an issue',
    serverId: 'mcp-1',
    serverSlug: 'github',
    serverName: 'GitHub',
    ownerKind: 'mcp',
  })
  const inactiveApiTool = makePickerTool({
    id: 'legacy-1',
    name: 'legacy____ping',
    description: 'Health check',
    serverId: 'api-legacy',
    serverSlug: 'legacy',
    serverName: 'Legacy API',
    ownerKind: 'api',
    ownerActive: false,
    available: false,
    readOnly: true,
  })

  it('groups by owner with display name, kind, active flag and sorted tools', () => {
    const groups = buildToolPickerGroups([zendeskTool2, zendeskTool, githubTool, inactiveApiTool])
    expect(groups.map((group) => group.name)).toEqual(['GitHub', 'Legacy API', 'Zendesk Support'])
    const zendesk = groups.find((group) => group.slug === 'zendesk')!
    expect(zendesk).toMatchObject({ kind: 'api', active: true })
    expect(zendesk.tools.map((t) => t.name)).toEqual([
      'zendesk____create_ticket',
      'zendesk____list_tickets',
    ])
    const legacy = groups.find((group) => group.slug === 'legacy')!
    expect(legacy.active).toBe(false)
    expect(groups.find((group) => group.slug === 'github')?.kind).toBe('mcp')
  })

  it('searches across tool name and description, case-insensitively', () => {
    const groups = buildToolPickerGroups([zendeskTool2, zendeskTool, githubTool])

    const byName = filterToolPickerGroups(groups, 'create_issue')
    expect(byName).toHaveLength(1)
    expect(byName[0].tools.map((t) => t.id)).toEqual(['g1'])

    const byDescription = filterToolPickerGroups(groups, 'support tickets')
    expect(byDescription).toHaveLength(1)
    expect(byDescription[0].tools.map((t) => t.id)).toEqual(['z1'])

    // Empty search returns all groups/tools.
    expect(filterToolPickerGroups(groups, '   ')).toHaveLength(2)
    // Non-matching search drops every group.
    expect(filterToolPickerGroups(groups, 'no-such-tool')).toEqual([])
  })

  it('filters by owner display name, slug or id and drops empty groups', () => {
    const groups = buildToolPickerGroups([zendeskTool2, zendeskTool, githubTool])

    const byDisplayName = filterToolPickerGroups(groups, '', ['Zendesk Support'])
    expect(byDisplayName).toHaveLength(1)
    expect(byDisplayName[0].slug).toBe('zendesk')

    const bySlug = filterToolPickerGroups(groups, '', ['github'])
    expect(bySlug.map((g) => g.id)).toEqual(['github'])

    const combined = filterToolPickerGroups(groups, 'issue', ['Zendesk Support', 'github'])
    expect(combined).toHaveLength(1)
    expect(combined[0].tools.map((t) => t.id)).toEqual(['g1'])
  })
})

describe('skillToolPickerModel — paging', () => {
  function buildGroupedMany(count: number, ownerName = 'Big API'): ToolPickerTool[] {
    return Array.from({ length: count }, (_, index) =>
      makePickerTool({
        id: `big-${index + 1}`,
        name: `big____tool_${String(index + 1).padStart(3, '0')}`,
        serverId: 'big',
        serverSlug: 'big',
        serverName: ownerName,
        ownerKind: 'api',
      }),
    )
  }

  it('pages a large catalogue with group headers per page and continued markers', () => {
    const tools = buildGroupedMany(45)
    const groups = buildToolPickerGroups(tools)

    const page0 = paginateToolPickerRows(groups, 0, TOOL_PICKER_PAGE_SIZE)
    expect(page0.totalTools).toBe(45)
    expect(page0.totalPages).toBe(3)
    expect(page0.rows.filter((r) => r.type === 'tool')).toHaveLength(20)
    expect(page0.rows[0].type).toBe('group')
    expect(page0.rows[0].type === 'group' && page0.rows[0].continued).toBe(false)
    expect(page0.startIndex).toBe(0)
    expect(page0.endIndex).toBe(20)

    const page1 = paginateToolPickerRows(groups, 1, TOOL_PICKER_PAGE_SIZE)
    expect(page1.rows.filter((r) => r.type === 'tool')).toHaveLength(20)
    expect(page1.rows[0].type).toBe('group')
    expect(page1.rows[0].type === 'group' && page1.rows[0].continued).toBe(true)
    expect(page1.startIndex).toBe(20)

    const page2 = paginateToolPickerRows(groups, 2, TOOL_PICKER_PAGE_SIZE)
    expect(page2.rows.filter((r) => r.type === 'tool')).toHaveLength(5)
    expect(page2.endIndex).toBe(45)
  })

  it('clamps out-of-range pages and emits a new header when page starts in a new group', () => {
    const tools = [
      ...buildGroupedMany(5, 'Alpha API').map((t) => ({ ...t, id: `a-${t.id}` })),
      ...buildGroupedMany(5, 'Beta API').map((t) => ({
        ...t,
        id: `b-${t.id}`,
        serverSlug: 'beta',
        serverId: 'beta',
        serverName: 'Beta API',
        name: t.name.replace('big____', 'beta____'),
      })),
    ]
    const groups = buildToolPickerGroups(tools)
    const page = paginateToolPickerRows(groups, 99, 5)
    expect(page.page).toBe(1)
    expect(page.totalPages).toBe(2)
    expect(page.rows.filter((r) => r.type === 'group')).toHaveLength(1)
    const header = page.rows[0]
    expect(header.type).toBe('group')
    expect(header.type === 'group' && header.group.name).toBe('Beta API')
    expect(header.type === 'group' && header.continued).toBe(false)
  })
})

describe('skillToolPickerModel — bulk selection', () => {
  it('selects/clears only available non-read-only tools and preserves locked entries', () => {
    const tools = [
      { id: 'a', readOnly: false, available: true },
      { id: 'b', readOnly: false, available: true },
      { id: 'locked', readOnly: true, available: true },
      { id: 'unavailable', readOnly: true, available: false },
      { id: 'disabled', readOnly: false, available: false },
    ]
    const selected = toggleGroupSelection(tools, ['locked', 'other'], true)
    expect(Array.from(selected).sort()).toEqual(['a', 'b', 'locked', 'other'])

    const cleared = toggleGroupSelection(tools, selected, false)
    expect(Array.from(cleared).sort()).toEqual(['locked', 'other'])
  })
})
