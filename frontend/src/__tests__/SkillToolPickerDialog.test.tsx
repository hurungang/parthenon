/**
 * Optimised Skill tool picker dialog — S76–S82, S96.
 *
 * Verifies search (name + description), owner filter + clear, grouping badges
 * and counts, description reveal without changing selection, group bulk
 * select/clear respecting locked entries, large-catalogue paging, locked cc
 * entries, unavailable bound references and availability refresh after an
 * activation/rollback.
 */
import { useState } from 'react'
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'

vi.mock('react-i18next', async () => {
  const { tTest } = await import('./_i18nTestHelper')
  return { useTranslation: () => ({ t: tTest }) }
})

import {
  SkillToolPickerDialog,
  type SkillToolPickerDialogProps,
} from '../components/agents/SkillToolPickerDialog'
import {
  buildOwnerMetadata,
  buildPickerTools,
  type ToolPickerTool,
} from '../components/agents/skillToolPickerModel'
import type { McpTool } from '../types'

function makePickerTool(overrides: Partial<ToolPickerTool> & { id: string; name: string }): ToolPickerTool {
  return {
    originalName: overrides.name.split('____').pop() ?? overrides.name,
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

const API_OWNER = {
  id: 'api-1',
  slug: 'zendesk',
  name: 'Zendesk Support',
  kind: 'api' as const,
  status: 'active' as const,
}
const MCP_OWNER = {
  id: 'mcp-1',
  slug: 'github',
  name: 'GitHub',
  kind: 'mcp' as const,
  status: 'active' as const,
}

const API_TOOLS: ToolPickerTool[] = [
  makePickerTool({
    id: 'z1',
    name: 'zendesk____list_tickets',
    description: 'Lists support tickets',
    serverId: 'api-1',
    serverSlug: 'zendesk',
    serverName: 'Zendesk Support',
    ownerKind: 'api',
  }),
  makePickerTool({
    id: 'z2',
    name: 'zendesk____create_ticket',
    description: null,
    serverId: 'api-1',
    serverSlug: 'zendesk',
    serverName: 'Zendesk Support',
    ownerKind: 'api',
  }),
]

const GITHUB_TOOLS: ToolPickerTool[] = [
  makePickerTool({
    id: 'g1',
    name: 'github____create_issue',
    description: 'Creates a GitHub issue',
    serverId: 'mcp-1',
    serverSlug: 'github',
    serverName: 'GitHub',
    ownerKind: 'mcp',
  }),
]

const ALL_TOOLS = [...API_TOOLS, ...GITHUB_TOOLS]

function Harness({
  tools = ALL_TOOLS,
  initialSelected = [],
  ...rest
}: Partial<SkillToolPickerDialogProps> & {
  tools?: ToolPickerTool[]
  initialSelected?: string[]
}) {
  const [selected, setSelected] = useState<string[]>(initialSelected)
  return (
    <SkillToolPickerDialog
      open
      tools={tools}
      selectedIds={selected}
      onSelectedIdsChange={setSelected}
      onConfirm={rest.onConfirm ?? vi.fn()}
      onCancel={rest.onCancel ?? vi.fn()}
      loading={rest.loading}
      generateAfterSelect={rest.generateAfterSelect}
      hasReferencedCcTool={rest.hasReferencedCcTool}
    />
  )
}

function closeHelpPopover() {
  const dialogs = screen.queryAllByRole('dialog')
  if (dialogs.length > 0) {
    fireEvent.keyDown(dialogs[dialogs.length - 1], { key: 'Escape' })
  }
}

describe('SkillToolPickerDialog — search & owner filter', () => {
  it('searches by tool name and description and restores the list when cleared', () => {
    render(<Harness />)
    const search = screen.getByPlaceholderText('Search tools by name or description')

    fireEvent.change(search, { target: { value: 'tickets' } })
    expect(screen.getByText('zendesk____list_tickets')).toBeInTheDocument()
    expect(screen.queryByText('github____create_issue')).toBeNull()

    fireEvent.change(search, { target: { value: 'creates a github' } })
    expect(screen.getByText('github____create_issue')).toBeInTheDocument()
    expect(screen.queryByText('zendesk____list_tickets')).toBeNull()

    fireEvent.change(search, { target: { value: 'nothing-matches' } })
    expect(
      screen.getByText('No tools match the current search and filters.'),
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(screen.getByText('zendesk____list_tickets')).toBeInTheDocument()
    expect(screen.getByText('github____create_issue')).toBeInTheDocument()
  })

  it('filters by owning source display name and clears the filter', async () => {
    render(<Harness />)
    const ownerInput = screen.getByLabelText('Filter by source')

    fireEvent.keyDown(ownerInput, { key: 'ArrowDown' })
    const option = await screen.findByRole('option', { name: 'Zendesk Support' })
    fireEvent.click(option)

    expect(screen.getByText('zendesk____list_tickets')).toBeInTheDocument()
    expect(screen.getByText('zendesk____create_ticket')).toBeInTheDocument()
    expect(screen.queryByText('github____create_issue')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(screen.getByText('github____create_issue')).toBeInTheDocument()
  })
})

describe('SkillToolPickerDialog — grouping, badges & selection count', () => {
  it('groups by owner with kind + active badges, per-group count and live total selection count', () => {
    render(<Harness initialSelected={['g1']} />)

    // Group headers
    expect(screen.getByText('Zendesk Support')).toBeInTheDocument()
    expect(screen.getByText('GitHub')).toBeInTheDocument()
    expect(screen.getByText('API')).toBeInTheDocument()
    expect(screen.getByText('MCP')).toBeInTheDocument()
    expect(screen.getAllByText('Active').length).toBeGreaterThanOrEqual(2)
    // Per-group counts
    expect(screen.getAllByText('0 of 2 selected').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('1 of 1 selected').length).toBeGreaterThanOrEqual(1)
    // Total counts in toolbar pill and footer
    expect(screen.getByText('1 selected')).toBeInTheDocument()
    expect(screen.getByText('1 tool(s) selected')).toBeInTheDocument()

    const ticketCheckbox = screen.getByRole('checkbox', {
      name: 'zendesk____list_tickets',
    }) as HTMLInputElement
    expect(ticketCheckbox.checked).toBe(false)
    fireEvent.click(ticketCheckbox)
    expect(ticketCheckbox.checked).toBe(true)
    expect(screen.getByText('2 selected')).toBeInTheDocument()
    expect(screen.getByText('2 tool(s) selected')).toBeInTheDocument()
    expect(screen.getAllByText('1 of 2 selected').length).toBeGreaterThanOrEqual(1)
  })

  it('shows an inactive badge for an inactive owner', () => {
    const inactiveTool = makePickerTool({
      id: 'legacy',
      name: 'legacy____ping',
      serverId: 'api-legacy',
      serverSlug: 'legacy',
      serverName: 'Legacy API',
      ownerKind: 'api',
      ownerActive: false,
      available: false,
      readOnly: true,
    })
    render(<Harness tools={[inactiveTool]} initialSelected={['legacy']} />)
    expect(screen.getByText('Legacy API')).toBeInTheDocument()
    expect(screen.getByText('Inactive')).toBeInTheDocument()
  })
})

describe('SkillToolPickerDialog — description reveal', () => {
  it('toggles the description without changing selection and hides the affordance when absent', () => {
    render(<Harness />)

    expect(screen.queryByText('Lists support tickets')).toBeNull()
    const checkbox = screen.getByRole('checkbox', {
      name: 'zendesk____list_tickets',
    }) as HTMLInputElement
    expect(checkbox.checked).toBe(false)

    fireEvent.click(screen.getByTestId('skill-tool-help-z1'))
    expect(screen.getByText('Lists support tickets')).toBeInTheDocument()
    // Selection untouched by the reveal.
    expect(checkbox.checked).toBe(false)
    expect(screen.getByText('0 selected')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('skill-tool-help-z1'))
    expect(screen.queryByText('Lists support tickets')).toBeNull()
    expect(checkbox.checked).toBe(false)

    // No description -> no reveal affordance.
    expect(screen.queryByTestId('skill-tool-help-z2')).toBeNull()
  })
})

describe('SkillToolPickerDialog — bulk selection & locked entries', () => {
  it('selects and clears a group only for selectable tools, leaving locked cc entries pinned', () => {
    const ccTool = makePickerTool({
      id: 'cc-1',
      name: 'cc____create_skill',
      serverId: 'cc',
      serverSlug: 'cc',
      serverName: 'Control Center',
      ownerKind: 'system',
      readOnly: true,
      readOnlyCc: true,
    })
    const tools = [...API_TOOLS, ccTool]
    render(<Harness tools={tools} initialSelected={['cc-1']} hasReferencedCcTool />)

    const ccCheckbox = screen.getByRole('checkbox', {
      name: 'cc____create_skill',
    }) as HTMLInputElement
    expect(ccCheckbox.checked).toBe(true)
    expect(ccCheckbox.disabled).toBe(true)
    expect(screen.getByLabelText('Read-only')).toBeInTheDocument()
    // Referenced-cc note lives behind the picker help icon.
    fireEvent.click(screen.getByRole('button', { name: 'About tool selection' }))
    expect(
      screen.getByText(
        /Access to this tool requires the Control Center integration permission/,
      ),
    ).toBeInTheDocument()
    closeHelpPopover()

    const zendeskHeader = screen.getByText('Zendesk Support').closest('div') as HTMLElement
    fireEvent.click(within(zendeskHeader).getByRole('button', { name: 'Select all (2)' }))
    expect(
      (screen.getByRole('checkbox', { name: 'zendesk____list_tickets' }) as HTMLInputElement).checked,
    ).toBe(true)
    expect(
      (screen.getByRole('checkbox', { name: 'zendesk____create_ticket' }) as HTMLInputElement).checked,
    ).toBe(true)
    expect(ccCheckbox.checked).toBe(true)

    fireEvent.click(within(zendeskHeader).getByRole('button', { name: 'Clear' }))
    expect(
      (screen.getByRole('checkbox', { name: 'zendesk____list_tickets' }) as HTMLInputElement).checked,
    ).toBe(false)
    expect(
      (screen.getByRole('checkbox', { name: 'zendesk____create_ticket' }) as HTMLInputElement).checked,
    ).toBe(false)
    // Locked cc entry remains selected.
    expect(ccCheckbox.checked).toBe(true)
    expect(screen.getByText('1 selected')).toBeInTheDocument()
  })

  it('disables bulk actions when a group contains only read-only tools', () => {
    const ccTool = makePickerTool({
      id: 'cc-1',
      name: 'cc____create_skill',
      serverId: 'cc',
      serverSlug: 'cc',
      serverName: 'Control Center',
      ownerKind: 'system',
      readOnly: true,
      readOnlyCc: true,
    })
    render(<Harness tools={[ccTool]} initialSelected={['cc-1']} />)
    expect(screen.getByRole('button', { name: 'Select all (1)' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Clear' })).toBeDisabled()
  })
})

describe('SkillToolPickerDialog — unavailable bound references & availability refresh', () => {
  it('keeps an unavailable bound tool visible, checked-disabled and not selectable', () => {
    const owners = buildOwnerMetadata([], [API_OWNER, MCP_OWNER])
    const catalogue: McpTool[] = [
      {
        id: 'z1',
        name: 'zendesk____list_tickets',
        original_name: 'list_tickets',
        description: 'Lists support tickets',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'active',
        availability: 'available',
        input_schema: {},
        is_active: true,
        created_at: '2026-12-01T00:00:00Z',
        updated_at: '2026-12-01T00:00:00Z',
      },
      {
        id: 'z2',
        name: 'zendesk____delete_ticket',
        original_name: 'delete_ticket',
        description: 'Deletes a ticket',
        server_id: 'api-1',
        server_slug: 'zendesk',
        server_kind: 'api',
        server_status: 'active',
        availability: 'unavailable',
        input_schema: {},
        is_active: false,
        created_at: '2026-12-01T00:00:00Z',
        updated_at: '2026-12-01T00:00:00Z',
      },
    ]
    const tools = buildPickerTools({
      catalogueTools: catalogue,
      selectedIds: ['z1', 'z2'],
      boundEntries: [
        {
          id: 'z2',
          name: 'zendesk____delete_ticket',
          originalName: 'delete_ticket',
          serverSlug: 'zendesk',
          serverName: 'Zendesk Support',
          readOnly: false,
          readOnlyCc: false,
        },
      ],
      owners,
    })
    render(<Harness tools={tools} initialSelected={['z1', 'z2']} />)

    const boundCheckbox = screen.getByRole('checkbox', {
      name: 'zendesk____delete_ticket',
    }) as HTMLInputElement
    expect(boundCheckbox.checked).toBe(true)
    expect(boundCheckbox.disabled).toBe(true)
    expect(screen.getByText('Unavailable')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Bound tools that are unavailable in the active version stay visible read-only so bindings are never lost.',
      ),
    ).toBeInTheDocument()

    // The available operation is still independently selectable.
    const availableCheckbox = screen.getByRole('checkbox', {
      name: 'zendesk____list_tickets',
    }) as HTMLInputElement
    expect(availableCheckbox.disabled).toBe(false)
  })

  it('becomes selectable again after an activation/rollback restores availability while keeping the binding', () => {
    const unavailableTool = makePickerTool({
      id: 'z2',
      name: 'zendesk____delete_ticket',
      description: 'Deletes a ticket',
      serverId: 'api-1',
      serverSlug: 'zendesk',
      serverName: 'Zendesk Support',
      ownerKind: 'api',
      available: false,
      readOnly: true,
    })
    const { rerender } = render(
      <Harness tools={[unavailableTool]} initialSelected={['z2']} />,
    )
    let checkbox = screen.getByRole('checkbox', {
      name: 'zendesk____delete_ticket',
    }) as HTMLInputElement
    expect(checkbox.checked).toBe(true)
    expect(checkbox.disabled).toBe(true)

    const restoredTool: ToolPickerTool = {
      ...unavailableTool,
      available: true,
      readOnly: false,
    }
    rerender(<Harness tools={[restoredTool]} initialSelected={['z2']} />)
    checkbox = screen.getByRole('checkbox', {
      name: 'zendesk____delete_ticket',
    }) as HTMLInputElement
    expect(checkbox.checked).toBe(true)
    expect(checkbox.disabled).toBe(false)
    expect(screen.queryByText('Unavailable')).toBeNull()
  })
})

describe('SkillToolPickerDialog — large catalogue paging', () => {
  const BIG_TOOLS: ToolPickerTool[] = Array.from({ length: 45 }, (_, index) =>
    makePickerTool({
      id: `big-${index + 1}`,
      name: `big____tool_${String(index + 1).padStart(3, '0')}`,
      description: `Description ${index + 1}`,
      serverId: 'api-big',
      serverSlug: 'big',
      serverName: 'Big API',
      ownerKind: 'api',
    }),
  )

  it('pages stably, marks continued groups, preserves selection counts and resets on search', () => {
    render(<Harness tools={BIG_TOOLS} initialSelected={[]} />)

    expect(screen.getByText('Showing 1–20 of 45 tools · 1 of 1 source(s) shown')).toBeInTheDocument()
    expect(screen.getByText('Page 1 of 3')).toBeInTheDocument()
    expect(screen.getByText('big____tool_001')).toBeInTheDocument()
    expect(screen.queryByText('big____tool_021')).toBeNull()
    expect(screen.getByRole('button', { name: 'Prev' })).toBeDisabled()

    // Select on page 1
    fireEvent.click(screen.getByRole('checkbox', { name: 'big____tool_001' }))
    expect(screen.getByText('1 selected')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText('Page 2 of 3')).toBeInTheDocument()
    expect(screen.getByText('Showing 21–40 of 45 tools · 1 of 1 source(s) shown')).toBeInTheDocument()
    expect(screen.getByText('(continued)')).toBeInTheDocument()
    expect(screen.getByText('big____tool_021')).toBeInTheDocument()
    expect(screen.queryByText('big____tool_001')).toBeNull()

    // Selection survives paging; toggling on page 2 updates the global count.
    expect(screen.getByText('1 selected')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: 'big____tool_021' }))
    expect(screen.getByText('2 selected')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText('Page 3 of 3')).toBeInTheDocument()
    expect(screen.getByText('big____tool_045')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()

    // Search resets paging back to page 1 and filters across all pages.
    fireEvent.change(screen.getByPlaceholderText('Search tools by name or description'), {
      target: { value: 'tool_001' },
    })
    expect(screen.getByText('Page 1 of 1')).toBeInTheDocument()
    expect(screen.getByText('big____tool_001')).toBeInTheDocument()
    expect(screen.getByText('2 selected')).toBeInTheDocument()
  })
})
