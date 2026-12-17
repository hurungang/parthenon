/**
 * API Integrations list page — S64–S67, S99, S115.
 *
 * Renders the real hooks against a mocked `apiClient` (with in-memory state)
 * so delete/lifecycle refreshes are asserted through actual query
 * invalidation — no page reload involved.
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

import { ApiIntegrationsListPage } from '../pages/api-integrations/ApiIntegrationsListPage'

interface FixtureIntegration {
  id: string
  name: string
  slug: string
  description?: string | null
  status: 'draft' | 'active' | 'inactive'
  active_version_number?: number | null
  active_version_id?: string | null
  version_count?: number
  exposed_count?: number
  catalogue_count?: number
  session_count?: number
  last_updated_at?: string | null
}

function makeIntegration(overrides: Partial<FixtureIntegration> & { id: string; name: string; slug: string }) {
  return {
    kind: 'api',
    status: 'draft',
    version_count: 1,
    exposed_count: 0,
    catalogue_count: 0,
    session_count: 0,
    last_updated_at: '2026-12-01T10:00:00Z',
    ...overrides,
  } as FixtureIntegration
}

const ACTIVE_INTEGRATION = makeIntegration({
  id: 'int-active',
  name: 'Zendesk Support',
  slug: 'zendesk',
  description: 'Support tickets API',
  status: 'active',
  active_version_number: 2,
  active_version_id: 'v2',
  version_count: 2,
  exposed_count: 2,
  catalogue_count: 3,
  session_count: 1,
})

const DRAFT_INTEGRATION = makeIntegration({
  id: 'int-draft',
  name: 'Inventory API',
  slug: 'inventory',
  status: 'draft',
  active_version_number: null,
  active_version_id: null,
  version_count: 1,
  exposed_count: 0,
  catalogue_count: 4,
  session_count: 0,
})

interface MockState {
  integrations: FixtureIntegration[]
  versions: Record<string, unknown[]>
  sessions: Record<string, unknown[]>
}

let state: MockState

function installApiMocks() {
  apiClientMock.get.mockImplementation(async (url: string) => {
    if (url === '/api-integrations') {
      return { data: state.integrations.map((item) => ({ ...item })) }
    }
    const versionsMatch = url.match(/^\/api-integrations\/([^/]+)\/versions$/)
    if (versionsMatch) {
      return { data: state.versions[versionsMatch[1]] ?? [] }
    }
    const versionDetailMatch = url.match(/^\/api-integrations\/([^/]+)\/versions\/([^/]+)$/)
    if (versionDetailMatch) {
      const versions = (state.versions[versionDetailMatch[1]] ?? []) as Array<{ id: string }>
      const found = versions.find((v) => v.id === versionDetailMatch[2])
      return { data: found ?? null }
    }
    const sessionsMatch = url.match(/^\/api-integrations\/([^/]+)\/sessions$/)
    if (sessionsMatch) {
      return { data: state.sessions[sessionsMatch[1]] ?? [] }
    }
    const detailMatch = url.match(/^\/api-integrations\/([^/]+)$/)
    if (detailMatch) {
      const integration = state.integrations.find((i) => i.id === detailMatch[1])
      if (!integration) throw new Error('not found')
      return {
        data: {
          ...integration,
          versions: state.versions[integration.id] ?? [],
          catalogue: [],
        },
      }
    }
    throw new Error(`Unexpected GET ${url}`)
  })

  apiClientMock.delete.mockImplementation(async (url: string) => {
    const match = url.match(/^\/api-integrations\/([^/]+)$/)
    if (match) {
      state.integrations = state.integrations.filter((i) => i.id !== match[1])
    }
    return { data: null }
  })

  apiClientMock.post.mockImplementation(async (url: string) => {
    const lifecycle = url.match(/^\/api-integrations\/([^/]+)\/(activate|deactivate)$/)
    if (lifecycle) {
      const [, id, action] = lifecycle
      state.integrations = state.integrations.map((i) =>
        i.id === id ? { ...i, status: action === 'activate' ? 'active' : 'inactive' } : i,
      )
      return { data: { integration_id: id, status: action === 'activate' ? 'active' : 'inactive' } }
    }
    return { data: {} }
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

function renderPage() {
  return render(<ApiIntegrationsListPage />, { wrapper })
}

beforeEach(() => {
  vi.clearAllMocks()
  state = {
    integrations: [
      { ...ACTIVE_INTEGRATION },
      { ...DRAFT_INTEGRATION },
    ],
    versions: {
      'int-active': [
        {
          id: 'v1',
          version_number: 1,
          status: 'inactive',
          spec_title: 'Zendesk',
          spec_version: '1.0.0',
          base_url: 'https://api.zendesk.com',
          catalogue_count: 2,
          exposed_count: 1,
          editable: false,
        },
        {
          id: 'v2',
          version_number: 2,
          status: 'active',
          spec_title: 'Zendesk',
          spec_version: '2.0.0',
          base_url: 'https://api.zendesk.com',
          catalogue_count: 3,
          exposed_count: 2,
          editable: true,
          operations: [],
        },
      ],
      'int-draft': [
        {
          id: 'd1',
          version_number: 1,
          status: 'draft',
          catalogue_count: 4,
          exposed_count: 1,
          editable: true,
          operations: [],
        },
      ],
    },
    sessions: {},
  }
  installApiMocks()
})

function closeHelpPopover() {
  const dialogs = screen.queryAllByRole('dialog')
  if (dialogs.length > 0) {
    fireEvent.keyDown(dialogs[dialogs.length - 1], { key: 'Escape' })
  }
}

describe('ApiIntegrationsListPage', () => {
  it('renders summary counts, status chips, session/exposed counts and version indicators', async () => {
    renderPage()

    expect(await screen.findByText('Zendesk Support')).toBeInTheDocument()
    expect(screen.getByText('Inventory API')).toBeInTheDocument()

    expect(screen.getByText('2 integration(s) · 1 active · 1 draft')).toBeInTheDocument()

    // Status chips
    expect(screen.getAllByText('Active').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('Draft').length).toBeGreaterThanOrEqual(1)

    // Active row: exposed of catalogue + active-version indicator
    expect(screen.getByText('2 of 3 in catalogue')).toBeInTheDocument()
    expect(screen.getByText('Version 2 active')).toBeInTheDocument()

    // Draft row: zero live tools, selected-of-catalogue + explicit no-active-version indicator
    const draftRowSummary = screen.getByText('Inventory API').closest('tr')!
    expect(draftRowSummary.textContent).toContain('0 selected · 4 in catalogue')
    expect(screen.getByText('Draft · no active version')).toBeInTheDocument()

    // Session count is rendered as its own cell value
    const activeRow = screen.getByText('Zendesk Support').closest('tr')!
    expect(within(activeRow).getByText('1')).toBeInTheDocument()
  })

  it('shows a loading indicator while the list query is pending', async () => {
    apiClientMock.get.mockImplementationOnce(() => new Promise(() => {}))
    renderPage()
    expect(screen.getByRole('progressbar')).toBeInTheDocument()
  })

  it('shows the error state when the list request fails', async () => {
    apiClientMock.get.mockRejectedValueOnce(new Error('List request failed'))
    renderPage()
    expect(await screen.findByText('List request failed')).toBeInTheDocument()
  })

  it('renders the empty state with a create action', async () => {
    state.integrations = []
    renderPage()
    expect(await screen.findByText('No API integrations yet')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About API Integrations' }))
    expect(
      await screen.findByText(
        'Create an integration, import an OpenAPI 3.x specification and choose the operations to expose.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()

    const createButtons = screen.getAllByRole('button', { name: /Create API Integration/ })
    fireEvent.click(createButtons[createButtons.length - 1])
    expect(mockNavigate).toHaveBeenCalledWith('/api-integrations/new')
  })

  it('navigates to create, edit and upgrade routes from the actions', async () => {
    renderPage()
    await screen.findByText('Zendesk Support')

    fireEvent.click(screen.getByRole('button', { name: 'Create API Integration' }))
    expect(mockNavigate).toHaveBeenCalledWith('/api-integrations/new')

    const activeRow = screen.getByText('Zendesk Support').closest('tr')!
    fireEvent.click(within(activeRow).getByRole('button', { name: 'Edit integration' }))
    expect(mockNavigate).toHaveBeenCalledWith('/api-integrations/int-active/edit')

    fireEvent.click(
      within(activeRow).getByRole('button', { name: 'Upgrade specification — new version' }),
    )
    expect(mockNavigate).toHaveBeenCalledWith('/api-integrations/int-active/upgrade')
  })

  it('opens the operation catalogue and sessions dialogs from row actions', async () => {
    renderPage()
    const activeRow = (await screen.findByText('Zendesk Support')).closest('tr')!

    fireEvent.click(within(activeRow).getByRole('button', { name: 'Operations & versions' }))
    expect(
      await screen.findByText('Operation catalogue — Zendesk Support'),
    ).toBeInTheDocument()
    // Close the catalogue dialog
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    const refreshedRow = screen.getByText('Zendesk Support').closest('tr')!
    fireEvent.click(within(refreshedRow).getByRole('button', { name: 'Manage sessions' }))
    expect(await screen.findByText('Sessions — Zendesk Support')).toBeInTheDocument()
  })

  it('deletes with an impact warning and refreshes the list without a page reload', async () => {
    renderPage()
    const activeRow = (await screen.findByText('Zendesk Support')).closest('tr')!
    fireEvent.click(within(activeRow).getByRole('button', { name: 'Delete integration' }))

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Delete API integration?')).toBeInTheDocument()
    expect(
      within(dialog).getByText(/Delete Zendesk Support \(zendesk\)\?/),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(/Its 2 exposed tool\(s\) will be removed from the tool registry/),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(/Its 1 session\(s\) and stored credentials will be deleted\./),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(
        'After deletion, the slug zendesk can be reused for a new integration.',
      ),
    ).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete integration' }))

    await waitFor(() =>
      expect(apiClientMock.delete).toHaveBeenCalledWith('/api-integrations/int-active'),
    )
    await waitFor(() => expect(screen.queryByText('Zendesk Support')).toBeNull())
    // List refreshed automatically via invalidation — no page reload.
    expect(screen.getByText('Inventory API')).toBeInTheDocument()
    expect(screen.getByText('1 integration(s) · 0 active · 1 draft')).toBeInTheDocument()
  })

  it('shows the draft delete impact warning when no tools are exposed', async () => {
    renderPage()
    const draftRow = (await screen.findByText('Inventory API')).closest('tr')!
    fireEvent.click(within(draftRow).getByRole('button', { name: 'Delete integration' }))

    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText(
        'This draft exposes no tools. Its configuration and sessions will be removed.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  })

  it('displays a permission error first in the delete dialog and clears it on reopen', async () => {
    apiClientMock.delete.mockRejectedValueOnce({
      response: {
        data: {
          detail: {
            detail: 'Missing permission',
            required_permission: {
              resource_type: 'integration::api_integration',
              action: 'manage',
            },
          },
        },
      },
    })
    renderPage()
    const activeRow = (await screen.findByText('Zendesk Support')).closest('tr')!
    fireEvent.click(within(activeRow).getByRole('button', { name: 'Delete integration' }))

    let dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete integration' }))

    await waitFor(() => {
      expect(within(dialog).getByText('Permission Denied:')).toBeInTheDocument()
    })
    expect(within(dialog).getByText(/integration::api_integration/)).toBeInTheDocument()
    // The error is rendered as the FIRST element of the dialog content.
    const content = dialog.querySelector('.MuiDialogContent-root') as HTMLElement
    expect(content.firstElementChild?.textContent).toContain('Permission Denied:')
    // Delete failed -> row remains.
    expect(screen.getByText('Zendesk Support')).toBeInTheDocument()

    // Close and reopen: the error must be cleared.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    fireEvent.click(within(activeRow).getByRole('button', { name: 'Delete integration' }))
    dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByText('Permission Denied:')).toBeNull()
  })

  it('deactivates and reactivates an integration and shows a success notice', async () => {
    renderPage()
    const activeRow = (await screen.findByText('Zendesk Support')).closest('tr')!
    fireEvent.click(within(activeRow).getByRole('button', { name: 'Deactivate integration' }))

    await waitFor(() =>
      expect(
        screen.getByText(
          'Integration deactivated — its tools are no longer available to skills or agents.',
        ),
      ).toBeInTheDocument(),
    )
    expect(apiClientMock.post).toHaveBeenCalledWith('/api-integrations/int-active/deactivate')

    // Reactivate action appears for the inactive-row status
    state.integrations = [
      { ...ACTIVE_INTEGRATION, status: 'inactive' },
      { ...DRAFT_INTEGRATION },
    ]
    await waitFor(() => {
      const row = screen.getByText('Zendesk Support').closest('tr')!
      expect(within(row).getByRole('button', { name: 'Reactivate integration' })).toBeInTheDocument()
    })
    const inactiveRow = screen.getByText('Zendesk Support').closest('tr')!
    fireEvent.click(within(inactiveRow).getByRole('button', { name: 'Reactivate integration' }))
    await waitFor(() =>
      expect(
        screen.getByText(
          'Integration reactivated — its exposed tools are live again.',
        ),
      ).toBeInTheDocument(),
    )
    expect(apiClientMock.post).toHaveBeenCalledWith('/api-integrations/int-active/activate')
  })

  it('does not render lifecycle or delete controls for draft rows beyond actions that apply', async () => {
    renderPage()
    const draftRow = (await screen.findByText('Inventory API')).closest('tr')!
    expect(within(draftRow).queryByRole('button', { name: /Deactivate integration/ })).toBeNull()
    expect(within(draftRow).queryByRole('button', { name: /Reactivate integration/ })).toBeNull()
    expect(within(draftRow).getByRole('button', { name: 'Edit integration' })).toBeInTheDocument()
    expect(within(draftRow).getByRole('button', { name: 'Delete integration' })).toBeInTheDocument()
  })
})
