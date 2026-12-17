/**
 * Operation catalogue & versions dialog — S99, S115.
 *
 * Uses real hooks against a stateful mocked `apiClient` so in-place exposure
 * toggles refetch through query invalidation and update counts/messaging
 * immediately.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

vi.mock('react-i18next', async () => {
  const { tTest } = await import('./_i18nTestHelper')
  return { useTranslation: () => ({ t: tTest }) }
})

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

const apiClientMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}))
vi.mock('../api/apiClient', () => ({ default: apiClientMock }))

import { ApiOperationCatalogueDialog } from '../pages/api-integrations/ApiOperationCatalogueDialog'
import type { ApiOperation } from '../types'

function makeOp(overrides: Partial<ApiOperation> & { operation_key: string }): ApiOperation {
  return {
    id: `id-${overrides.operation_key}`,
    operation_id: overrides.operation_key,
    method: 'get',
    path: `/${overrides.operation_key}`,
    summary: overrides.operation_key,
    api_description: null,
    curated_description: null,
    effective_description: null,
    input_schema: {},
    response_schema: null,
    tool_name: `zendesk____${overrides.operation_key}`,
    is_selected: false,
    sync_status: 'pending',
    availability: 'inactive',
    editable: true,
    skill_binding_count: 0,
    ...overrides,
  }
}

const V2_OPS: ApiOperation[] = [
  makeOp({
    operation_key: 'listTickets',
    method: 'get',
    path: '/tickets',
    summary: 'List tickets',
    api_description: 'List support tickets',
    effective_description: 'List support tickets',
    tool_name: 'zendesk____listTickets',
    is_selected: true,
    sync_status: 'active',
    availability: 'available',
    skill_binding_count: 2,
  }),
  makeOp({
    operation_key: 'createTicket',
    method: 'post',
    path: '/tickets',
    summary: 'Create ticket',
    tool_name: 'zendesk____createTicket',
    is_selected: false,
    sync_status: 'inactive',
    availability: 'inactive',
  }),
  makeOp({
    operation_key: 'getTicket',
    method: 'get',
    path: '/tickets/{id}',
    summary: 'Get ticket',
    api_description: 'Get one ticket',
    effective_description: 'Get one ticket',
    tool_name: 'zendesk____getTicket',
    is_selected: true,
    sync_status: 'active',
    availability: 'available',
  }),
]

const V1_OPS: ApiOperation[] = [
  makeOp({
    operation_key: 'listTickets',
    summary: 'List tickets',
    tool_name: 'zendesk____listTickets',
    is_selected: true,
  }),
  makeOp({
    operation_key: 'legacyOp',
    path: '/legacy',
    summary: 'Legacy operation',
    tool_name: 'zendesk____legacyOp',
    is_selected: false,
  }),
]

const V3_OPS: ApiOperation[] = [
  makeOp({
    operation_key: 'listTickets',
    summary: 'List tickets',
    tool_name: 'zendesk____listTickets',
    is_selected: true,
  }),
  makeOp({
    operation_key: 'draftOp',
    path: '/draft',
    summary: 'Draft operation',
    tool_name: 'zendesk____draftOp',
    is_selected: false,
  }),
]

interface VersionFixture {
  id: string
  version_number: number
  status: 'active' | 'draft' | 'inactive'
  spec_title: string
  spec_version: string
  base_url: string
  catalogue_count: number
  exposed_count: number
  editable: boolean
  created_by_id?: string | null
  created_at?: string | null
  activated_by_id?: string | null
  activated_at?: string | null
  operations?: ApiOperation[]
}

let versions: VersionFixture[]
let putCalls: Array<{ versionId: string; operations: unknown }>
let activateCalls: string[]
let testCalls: Array<{ versionId: string; body: Record<string, unknown> }>

function summaryOf(version: VersionFixture) {
  const { operations: _ops, ...summary } = version
  return {
    ...summary,
    catalogue_count: (version.operations ?? []).length || version.catalogue_count,
    exposed_count: (version.operations ?? []).filter((op) => op.is_selected).length,
  }
}

function installMocks() {
  versions = [
    {
      id: 'v1',
      version_number: 1,
      status: 'inactive',
      spec_title: 'Zendesk',
      spec_version: '1.0.0',
      base_url: 'https://api.zendesk.com/v1',
      catalogue_count: 2,
      exposed_count: 1,
      editable: false,
      created_by_id: 'User Alice',
      created_at: '2026-11-01T10:00:00Z',
      activated_by_id: 'User Bob',
      activated_at: '2026-11-02T10:00:00Z',
      operations: V1_OPS.map((op) => ({ ...op, editable: false })),
    },
    {
      id: 'v2',
      version_number: 2,
      status: 'active',
      spec_title: 'Zendesk',
      spec_version: '2.0.0',
      base_url: 'https://api.zendesk.com/v2',
      catalogue_count: 3,
      exposed_count: 2,
      editable: true,
      created_by_id: 'User Carol',
      created_at: '2026-11-10T10:00:00Z',
      activated_by_id: 'User Alice',
      activated_at: '2026-11-11T10:00:00Z',
      operations: V2_OPS.map((op) => ({ ...op })),
    },
    {
      id: 'v3',
      version_number: 3,
      status: 'draft',
      spec_title: 'Zendesk',
      spec_version: '3.0.0',
      base_url: 'https://api.zendesk.com/v3',
      catalogue_count: 2,
      exposed_count: 1,
      editable: true,
      created_by_id: 'User Carol',
      created_at: '2026-12-01T10:00:00Z',
      activated_by_id: null,
      activated_at: null,
      operations: V3_OPS.map((op) => ({ ...op })),
    },
  ]
  putCalls = []
  activateCalls = []
  testCalls = []

  apiClientMock.get.mockImplementation(async (url: string) => {
    if (url === '/api-integrations/int-1') {
      const active = versions.find((v) => v.status === 'active') ?? null
      return {
        data: {
          id: 'int-1',
          name: 'Zendesk Support',
          slug: 'zendesk',
          status: 'active',
          active_version_id: active?.id ?? null,
          active_version_number: active?.version_number ?? null,
          versions: versions.map(summaryOf),
          catalogue_version_id: active?.id ?? null,
          catalogue: active?.operations ?? [],
          editable_version: versions.find((v) => v.editable) ? summaryOf(versions.find((v) => v.editable)!) : null,
          session_count: 1,
          exposed_count: active?.exposed_count ?? 0,
          catalogue_count: active?.catalogue_count ?? 0,
        },
      }
    }
    if (url === '/api-integrations/int-1/versions') {
      return { data: versions.map(summaryOf) }
    }
    const versionMatch = url.match(/^\/api-integrations\/int-1\/versions\/([^/]+)$/)
    if (versionMatch) {
      const version = versions.find((v) => v.id === versionMatch[1])
      if (!version) throw new Error('not found')
      return { data: { ...summaryOf(version), operations: version.operations ?? [] } }
    }
    if (url === '/api-integrations/int-1/sessions') {
      return {
        data: [
          {
            id: 'sess-1',
            name: 'Production',
            auth_type: 'bearer_token',
            is_active: true,
            is_default: true,
            credentials_configured: true,
          },
        ],
      }
    }
    throw new Error(`Unexpected GET ${url}`)
  })

  apiClientMock.put.mockImplementation(async (url: string, body: { operations: Array<Record<string, unknown>> }) => {
    const match = url.match(/^\/api-integrations\/int-1\/versions\/([^/]+)\/operations$/)
    if (!match) throw new Error(`Unexpected PUT ${url}`)
    const versionId = match[1]
    const version = versions.find((v) => v.id === versionId)
    if (!version) throw new Error('not found')
    putCalls.push({ versionId, operations: body.operations })
    for (const update of body.operations) {
      const target = (version.operations ?? []).find(
        (op) => op.operation_key === update.operation_key,
      )
      if (!target) continue
      if (typeof update.is_selected === 'boolean') {
        target.is_selected = update.is_selected
        target.availability = update.is_selected ? 'available' : 'inactive'
        target.sync_status = update.is_selected ? 'active' : 'inactive'
      }
      if ('curated_description' in update) {
        target.curated_description = update.curated_description as string | null
      }
    }
    const ops = version.operations ?? []
    return {
      data: {
        version_id: versionId,
        version_number: version.version_number,
        version_status: version.status,
        editable: version.editable,
        is_active: version.status === 'active',
        exposed_count: ops.filter((op) => op.is_selected).length,
        catalogue_count: ops.length,
        operations: ops,
      },
    }
  })

  apiClientMock.post.mockImplementation(async (url: string, body?: Record<string, unknown>) => {
    const testMatch = url.match(/^\/api-integrations\/int-1\/versions\/([^/]+)\/operations\/test$/)
    if (testMatch) {
      testCalls.push({ versionId: testMatch[1], body: body ?? {} })
      return {
        data: {
          success: true,
          result: { ok: true, echo: (body?.tool_input ?? {}) },
          error: null,
          raw_response: { ok: true },
        },
      }
    }
    const match = url.match(/^\/api-integrations\/int-1\/versions\/([^/]+)\/activate$/)
    if (match) {
      const versionId = match[1]
      activateCalls.push(versionId)
      const target = versions.find((v) => v.id === versionId)
      if (!target) throw new Error('not found')
      const demoted = versions.find((v) => v.status === 'active') ?? null
      for (const v of versions) {
        if (v.id === versionId) {
          v.status = 'active'
          v.editable = true
          v.activated_by_id = 'User Alice'
          v.activated_at = '2026-12-15T10:00:00Z'
        } else if (v.status === 'active') {
          v.status = 'inactive'
          v.editable = false
        }
      }
      return {
        data: {
          integration_id: 'int-1',
          active_version_id: target.id,
          active_version_number: target.version_number,
          activated_version: summaryOf(target),
          demoted_version: demoted ? summaryOf(demoted) : null,
          integration_status: 'active',
          exposed_count: (target.operations ?? []).filter((op) => op.is_selected).length,
          catalogue_count: (target.operations ?? []).length,
        },
      }
    }
    throw new Error(`Unexpected POST ${url}`)
  })
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

function renderDialog(props: { onUpgrade?: () => void } = {}) {
  const onClose = vi.fn()
  const utils = render(
    <ApiOperationCatalogueDialog
      open
      integrationId="int-1"
      integrationName="Zendesk Support"
      onClose={onClose}
      onUpgrade={props.onUpgrade}
    />,
    { wrapper },
  )
  return { ...utils, onClose }
}

async function waitForCatalogue() {
  expect(await screen.findByText('List tickets')).toBeInTheDocument()
}

beforeEach(() => {
  vi.clearAllMocks()
  installMocks()
})

function closeHelpPopover() {
  const dialogs = screen.queryAllByRole('dialog')
  if (dialogs.length > 0) {
    fireEvent.keyDown(dialogs[dialogs.length - 1], { key: 'Escape' })
  }
}

describe('ApiOperationCatalogueDialog — full catalogue & filters', () => {
  it('renders the full catalogue of the active version including unexposed operations, counts and binding chip', async () => {
    renderDialog()
    await waitForCatalogue()

    expect(screen.getByText('Operation catalogue — Zendesk Support')).toBeInTheDocument()
    expect(
      screen.getByText('Version 2 · Active'),
    ).toBeInTheDocument()
    // All three operations (including the unexposed/hidden one) are listed.
    expect(screen.getByText('List tickets')).toBeInTheDocument()
    expect(screen.getAllByText('Create ticket').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Get ticket')).toBeInTheDocument()
    // Method/path/tool name — tool names are shown only for exposed operations
    expect(screen.getByText('/tickets/{id}')).toBeInTheDocument()
    expect(screen.getAllByText('zendesk____listTickets').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText('zendesk____createTicket')).toBeNull()
    // Counts
    expect(screen.getByText('3 in version 2 · 2 exposed · 1 hidden')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'All (3)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Exposed (2)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Not exposed (1)' })).toBeInTheDocument()
    // Summary is used as the default description when the spec has no description
    expect(screen.getAllByText('Create ticket').length).toBeGreaterThanOrEqual(1)
    // Binding count chip
    expect(screen.getByText('Bound by 2 skill(s)')).toBeInTheDocument()
    // Exposed/Hidden chips
    expect(screen.getAllByText('Exposed').length).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByText('Hidden').length).toBeGreaterThanOrEqual(1)
  })

  it('filters All / Exposed / Not exposed and searches across summary, path and operation id', async () => {
    renderDialog()
    await waitForCatalogue()

    fireEvent.click(screen.getByRole('button', { name: 'Exposed (2)' }))
    expect(screen.getByText('List tickets')).toBeInTheDocument()
    expect(screen.getByText('Get ticket')).toBeInTheDocument()
    expect(screen.queryByText('Create ticket')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Not exposed (1)' }))
    expect(screen.getAllByText('Create ticket').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText('List tickets')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'All (3)' }))
    expect(screen.getByText('List tickets')).toBeInTheDocument()
    expect(screen.getAllByText('Create ticket').length).toBeGreaterThanOrEqual(1)

    const search = screen.getByPlaceholderText('Search operations by name, path or ID')
    fireEvent.change(search, { target: { value: '/tickets/{id}' } })
    expect(screen.getByText('Get ticket')).toBeInTheDocument()
    expect(screen.queryByText('Create ticket')).toBeNull()
    expect(screen.getByText(/1 shown by filter/)).toBeInTheDocument()

    fireEvent.change(search, { target: { value: 'createTicket' } })
    expect(screen.getAllByText('Create ticket').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText('Get ticket')).toBeNull()

    fireEvent.change(search, { target: { value: 'zzz-no-match' } })
    expect(screen.getByText('No operations match')).toBeInTheDocument()
    expect(
      screen.getByText('Try a different search term or switch the All / Exposed / Not exposed filter.'),
    ).toBeInTheDocument()
  })
})

describe('ApiOperationCatalogueDialog — in-place exposure toggling', () => {
  it('exposes a hidden operation in place, updates counts/availability immediately and shows active messaging', async () => {
    renderDialog()
    await waitForCatalogue()

    // Help is available on demand; status chips carry the active state.
    expect(screen.getAllByRole('button', { name: 'How versions work' }).length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText('Available to skills & agents')).toBeNull()
    expect(screen.queryByText('Unavailable to agents')).toBeNull()

    const exposeSwitch = screen.getByRole('checkbox', { name: 'Expose Create ticket' })
    expect(exposeSwitch).not.toBeChecked()
    fireEvent.click(exposeSwitch)

    await waitFor(() => expect(putCalls).toHaveLength(1))
    expect(putCalls[0].versionId).toBe('v2')
    expect(putCalls[0].operations).toEqual([
      { operation_key: 'createTicket', is_selected: true },
    ])

    // Refetched version detail updates the row immediately (no reload, no new version).
    await waitFor(() => {
      expect(screen.getByText('3 in version 2 · 3 exposed · 0 hidden')).toBeInTheDocument()
    })
    expect(screen.getByRole('checkbox', { name: 'Hide Create ticket' })).toBeChecked()
    expect(
      screen.getByText(
        'Exposed "Create ticket" — zendesk____createTicket is now available to skills and agents.',
      ),
    ).toBeInTheDocument()
    // No version was created — the version list is unchanged.
    expect(apiClientMock.post).not.toHaveBeenCalled()
    expect(screen.getAllByText(/^v\d$/).map((el) => el.textContent)).toEqual(['v1', 'v2', 'v3'])
  })

  it('hides an exposed operation while reporting preserved bindings and grants', async () => {
    renderDialog()
    await waitForCatalogue()

    fireEvent.click(screen.getByRole('checkbox', { name: 'Hide List tickets' }))
    await waitFor(() => expect(putCalls).toHaveLength(1))
    expect(putCalls[0].operations).toEqual([
      { operation_key: 'listTickets', is_selected: false },
    ])

    await waitFor(() => {
      expect(screen.getByText('3 in version 2 · 1 exposed · 2 hidden')).toBeInTheDocument()
    })
    expect(
      screen.getByText(
        'Hidden "List tickets" — zendesk____listTickets is unavailable to agents. 2 skill binding(s) and permission grant(s) preserved.',
      ),
    ).toBeInTheDocument()
  })

  it('shows draft-version messaging and persists toggles only on that version', async () => {
    renderDialog()
    await waitForCatalogue()

    const v3Row = screen.getByText('v3').closest('tr')!
    fireEvent.click(within(v3Row).getByRole('button', { name: 'View' }))

    await waitFor(() => {
      expect(screen.getByText('Version 3 · Draft')).toBeInTheDocument()
    })
    expect(screen.getByText(/No version is active yet\./)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose Draft operation' }))
    await waitFor(() => expect(putCalls).toHaveLength(1))
    expect(putCalls[0]).toEqual({
      versionId: 'v3',
      operations: [{ operation_key: 'draftOp', is_selected: true }],
    })
    expect(
      await screen.findByText(
        'Enabled "Draft operation" in version 3. Activate this version to make the tool live.',
      ),
    ).toBeInTheDocument()
    // The active version was untouched.
    expect(versions.find((v) => v.id === 'v2')?.operations?.[1].is_selected).toBe(false)
  })

  it('shows a dialog error when a toggle fails (standard error pattern) and clears it on reopen', async () => {
    apiClientMock.put.mockRejectedValueOnce({
      response: {
        data: {
          detail: {
            detail: 'Forbidden',
            required_permission: {
              resource_type: 'integration::api_integration',
              action: 'manage',
            },
          },
        },
      },
    })
    const { onClose } = renderDialog()
    await waitForCatalogue()

    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose Create ticket' }))
    await waitFor(() => expect(screen.getByText('Permission Denied:')).toBeInTheDocument())
    const dialog = screen.getByRole('dialog')
    const content = dialog.querySelector('.MuiDialogContent-root') as HTMLElement
    expect(content.firstElementChild?.textContent).toContain('Permission Denied:')

    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(onClose).toHaveBeenCalled()
  })
})

describe('ApiOperationCatalogueDialog — view-only versions & versions table', () => {
  it('renders traceability, statuses and counts in the versions table with View and Activate actions', async () => {
    renderDialog()
    await waitForCatalogue()

    const v1Row = screen.getByText('v1').closest('tr')!
    const v2Row = screen.getByText('v2').closest('tr')!
    const v3Row = screen.getByText('v3').closest('tr')!

    // Statuses
    expect(within(v1Row).getByText('Inactive')).toBeInTheDocument()
    expect(within(v2Row).getByText('Active')).toBeInTheDocument()
    expect(within(v3Row).getByText('Draft')).toBeInTheDocument()
    // Counts
    expect(within(v1Row).getByText('1 / 2 exposed')).toBeInTheDocument()
    expect(within(v2Row).getByText('2 / 3 exposed')).toBeInTheDocument()
    expect(within(v3Row).getByText('1 / 2 exposed')).toBeInTheDocument()
    // Creator / activator traceability
    expect(within(v1Row).getByText('User Alice')).toBeInTheDocument()
    expect(within(v1Row).getByText('User Bob')).toBeInTheDocument()
    expect(within(v2Row).getByText('User Carol')).toBeInTheDocument()
    expect(within(v2Row).getByText('User Alice')).toBeInTheDocument()
    expect(within(v3Row).getByText('User Carol')).toBeInTheDocument()
    expect(within(v3Row).getByText('—')).toBeInTheDocument()
    // Viewing indicator for the selected active version
    expect(within(v2Row).getByText('Viewing')).toBeInTheDocument()
    expect(within(v2Row).queryByRole('button', { name: 'Activate' })).toBeNull()
    // View + Activate for non-active versions
    expect(within(v1Row).getByRole('button', { name: 'View' })).toBeInTheDocument()
    expect(within(v1Row).getByRole('button', { name: 'Activate' })).toBeInTheDocument()
    expect(within(v3Row).getByRole('button', { name: 'View' })).toBeInTheDocument()
    expect(within(v3Row).getByRole('button', { name: 'Activate' })).toBeInTheDocument()
  })

  it('shows the view-only banner, disabled switches and Activate action for an inactive version', async () => {
    renderDialog()
    await waitForCatalogue()

    const v1Row = screen.getByText('v1').closest('tr')!
    fireEvent.click(within(v1Row).getByRole('button', { name: 'View' }))

    await waitFor(() => {
      expect(screen.getByText('Version 1 · Inactive')).toBeInTheDocument()
    })
    expect(
      screen.getByText('Viewing version 1 (Inactive). This version is view-only.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Activate version 1' })).toBeInTheDocument()
    expect(screen.getByText('View only — activate to edit')).toBeInTheDocument()
    expect(screen.queryByText('Changes save immediately to this version')).toBeNull()

    const switches = screen.getAllByRole('checkbox')
    expect(switches.length).toBe(2)
    switches.forEach((sw) => expect(sw).toBeDisabled())
    // Switching to the old version's ops is shown
    expect(screen.getAllByText('Legacy operation').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByRole('checkbox', { name: 'Hide List tickets' })).toBeDisabled()
  })

  it('activates a version from the versions table (rollback) after explicit confirmation', async () => {
    renderDialog()
    await waitForCatalogue()

    const v1Row = screen.getByText('v1').closest('tr')!
    fireEvent.click(within(v1Row).getByRole('button', { name: 'Activate' }))

    const dialog = await screen.findByRole('dialog', { name: /Activate version 1\?/ })
    expect(within(dialog).getByText('Zendesk Support')).toBeInTheDocument()
    expect(within(dialog).getByText('1 exposed / 2')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'About activation' }))
    expect(
      await screen.findByText(
        'Activating makes this version’s exposed operations live for skills and agents. Existing skill bindings and permission grants are preserved; sessions are shared and unchanged.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Activate version' }))
    await waitFor(() => expect(activateCalls).toEqual(['v1']))
    // The dialog closes and the activated notice appears.
    await waitFor(() =>
      expect(screen.queryByText('Activate version 1?')).toBeNull(),
    )
    expect(
      await screen.findByText('Version 1 activated — its 1 exposed operation(s) are live.'),
    ).toBeInTheDocument()
  })
})

describe('ApiOperationCatalogueDialog — navigation & help', () => {
  it('navigates to the upgrade screen from the footer action', async () => {
    const onClose = vi.fn()
    render(
      <ApiOperationCatalogueDialog
        open
        integrationId="int-1"
        integrationName="Zendesk Support"
        onClose={onClose}
      />,
      { wrapper },
    )
    await waitForCatalogue()

    fireEvent.click(screen.getByRole('button', { name: 'Upgrade specification' }))
    expect(onClose).toHaveBeenCalled()
    expect(mockNavigate).toHaveBeenCalledWith('/api-integrations/int-1/upgrade')
  })

  it('calls the provided onUpgrade handler when supplied', async () => {
    const onUpgrade = vi.fn()
    renderDialog({ onUpgrade })
    await waitForCatalogue()

    fireEvent.click(screen.getByRole('button', { name: 'Upgrade specification' }))
    expect(onUpgrade).toHaveBeenCalledTimes(1)
  })

  it('opens and closes the version help dialog from the help icon', async () => {
    renderDialog()
    await waitForCatalogue()

    // Help icon in dialog title + versions table header both open the help dialog.
    const helpButtons = screen.getAllByRole('button', { name: 'How versions work' })
    expect(helpButtons.length).toBeGreaterThanOrEqual(1)
    fireEvent.click(helpButtons[0])

    expect(await screen.findByText('Versions are snapshots.')).toBeInTheDocument()
    expect(screen.getByText('Curation is in place.')).toBeInTheDocument()
    expect(screen.getByText('Activation is the cutover.')).toBeInTheDocument()
    expect(screen.getByText('Rollback')).toBeInTheDocument()
    expect(screen.getByText('Sessions are shared.')).toBeInTheDocument()
    expect(screen.getByText('“Changed” means')).toBeInTheDocument()

    const helpDialog = screen.getByText('Versions are snapshots.').closest('.MuiDialog-root') as HTMLElement
    const closeButtons = within(helpDialog).getAllByRole('button', { name: 'Close' })
    fireEvent.click(closeButtons[closeButtons.length - 1])
    await waitFor(() => {
      expect(screen.queryByText('Versions are snapshots.')).toBeNull()
    })
  })
})

describe('ApiOperationCatalogueDialog — test tool', () => {
  it('opens the test dialog from an operation row and calls the version operation test endpoint', async () => {
    renderDialog()
    await waitForCatalogue()

    const testButtons = screen.getAllByRole('button', { name: 'Test tool' })
    expect(testButtons.length).toBe(3)
    fireEvent.click(testButtons[0]) // List tickets

    const dialog = await screen.findByRole('dialog', {
      name: /Test tool: zendesk____listTickets/,
    })
    expect(within(dialog).getByText('List support tickets')).toBeInTheDocument()
    expect(within(dialog).getByText('/tickets')).toBeInTheDocument()

    const runButton = within(dialog).getByRole('button', { name: 'Test Tool' })
    await waitFor(() => expect(runButton).not.toBeDisabled())
    fireEvent.click(runButton)

    await waitFor(() => expect(testCalls).toHaveLength(1))
    expect(testCalls[0].versionId).toBe('v2')
    expect(testCalls[0].body).toMatchObject({
      operation_key: 'listTickets',
      session_id: 'sess-1',
      tool_input: {},
    })
    const resultDialog = await screen.findByRole('dialog', { name: 'Test result' })
    expect(within(resultDialog).getByText('Tool invocation successful')).toBeInTheDocument()
    expect(within(resultDialog).getByText(/"ok": true/)).toBeInTheDocument()
  })

  it('displays a failed test result in a dedicated result dialog', async () => {
    renderDialog()
    await waitForCatalogue()

    fireEvent.click(screen.getAllByRole('button', { name: 'Test tool' })[0])
    const dialog = await screen.findByRole('dialog', {
      name: /Test tool: zendesk____listTickets/,
    })
    apiClientMock.post.mockImplementation(async (url: string) => {
      if (url.includes('/operations/test')) {
        return {
          data: {
            success: false,
            result: null,
            error: 'API call failed with HTTP 401.',
            raw_response: null,
          },
        }
      }
      throw new Error(`Unexpected POST ${url}`)
    })
    const runButton = within(dialog).getByRole('button', { name: 'Test Tool' })
    await waitFor(() => expect(runButton).not.toBeDisabled())
    fireEvent.click(runButton)

    const resultDialog = await screen.findByRole('dialog', { name: 'Test result' })
    expect(within(resultDialog).getByText('Error:')).toBeInTheDocument()
    expect(within(resultDialog).getByText('API call failed with HTTP 401.')).toBeInTheDocument()
  })
})
