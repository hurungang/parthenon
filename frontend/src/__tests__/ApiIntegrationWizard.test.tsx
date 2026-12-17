/**
 * API Integration wizard — S68–S71, S74, S88, S117.
 *
 * Covers stage navigation/state preservation, basic-info validation, initial
 * import rejection and full-catalogue curation (in place, no new version),
 * read-only spec snapshot + Upgrade entry in edit mode, sessions step, review
 * prerequisite gating, activation error display and edit-active save-in-place.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', async () => {
  const { tTest } = await import('./_i18nTestHelper')
  return { useTranslation: () => ({ t: tTest }) }
})

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

vi.mock('../hooks/useApiIntegrations', () => ({
  apiIntegrationKeys: { all: ['api-integrations'] },
  useApiIntegrations: vi.fn(),
  useApiIntegration: vi.fn(),
  useApiIntegrationOperations: vi.fn(),
  useApiIntegrationVersions: vi.fn(),
  useApiIntegrationVersion: vi.fn(),
  useApiIntegrationSessions: vi.fn(),
  useCreateApiIntegration: vi.fn(),
  useUpdateApiIntegration: vi.fn(),
  useDeleteApiIntegration: vi.fn(),
  useImportApiSpec: vi.fn(),
  useFetchSpecFromUrl: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useActivateApiIntegration: vi.fn(),
  useDeactivateApiIntegration: vi.fn(),
  useCreateApiSession: vi.fn(),
  useUpdateApiSession: vi.fn(),
  useDeleteApiSession: vi.fn(),
  useCompareApiVersion: vi.fn(),
  useSaveApiVersion: vi.fn(),
  useUpdateApiVersionOperations: vi.fn(),
  useSetApiOperationExposure: vi.fn(),
  useActivateApiVersion: vi.fn(),
  useDiscardApiVersion: vi.fn(),
}))

import {
  useActivateApiIntegration,
  useApiIntegration,
  useApiIntegrationSessions,
  useApiIntegrationVersion,
  useApiIntegrationVersions,
  useApiIntegrations,
  useCreateApiIntegration,
  useCreateApiSession,
  useDeactivateApiIntegration,
  useDeleteApiSession,
  useImportApiSpec,
  useUpdateApiIntegration,
  useUpdateApiSession,
  useUpdateApiVersionOperations,
  useActivateApiVersion,
} from '../hooks/useApiIntegrations'
import { ApiIntegrationWizard } from '../pages/api-integrations/ApiIntegrationWizard'
import type { ApiOperation, ApiSession } from '../types'

const OP_LIST: ApiOperation = {
  id: 'op-list',
  operation_key: 'listTickets',
  operation_id: 'listTickets',
  method: 'get',
  path: '/tickets',
  summary: 'List tickets',
  api_description: 'List support tickets from the Zendesk API',
  curated_description: null,
  effective_description: 'List support tickets from the Zendesk API',
  input_schema: { type: 'object', properties: { limit: { type: 'integer' } } },
  response_schema: null,
  tool_name: 'zendesk-support____listTickets',
  is_selected: false,
  sync_status: 'pending',
}

const OP_CREATE: ApiOperation = {
  id: 'op-create',
  operation_key: 'createTicket',
  operation_id: 'createTicket',
  method: 'post',
  path: '/tickets',
  summary: 'Create ticket',
  api_description: null,
  curated_description: null,
  effective_description: null,
  input_schema: { type: 'object' },
  response_schema: null,
  tool_name: 'zendesk-support____createTicket',
  is_selected: false,
  sync_status: 'pending',
}

const OP_GET: ApiOperation = {
  id: 'op-get',
  operation_key: 'getTicket',
  operation_id: 'getTicket',
  method: 'get',
  path: '/tickets/{id}',
  summary: 'Get ticket',
  api_description: 'Get one ticket',
  curated_description: null,
  effective_description: 'Get one ticket',
  input_schema: { type: 'object' },
  response_schema: null,
  tool_name: 'zendesk-support____getTicket',
  is_selected: false,
  sync_status: 'pending',
}

const VALID_SPEC = JSON.stringify({
  openapi: '3.0.0',
  info: { title: 'Zendesk API', version: '1.0.0' },
  paths: {},
})
const INVALID_SPEC = '{"swagger":"2.0","info":{"title":"Old","version":"1.0.0"}}'

const CREATED_INTEGRATION = {
  id: 'new-int',
  name: 'Zendesk Support',
  slug: 'zendesk-support',
  description: 'Support tickets API',
  status: 'draft',
  kind: 'api',
  exposed_count: 0,
  catalogue_count: 0,
  session_count: 0,
}

const IMPORT_RESULT = {
  integration_id: 'new-int',
  version: {
    id: 'v1',
    version_number: 1,
    status: 'draft',
    spec_title: 'Zendesk API',
    spec_version: '1.0.0',
    base_url: 'https://api.zendesk.com',
    catalogue_count: 3,
    exposed_count: 0,
    warnings: [{ field: 'paths', message: 'Operation is missing an operationId' }],
    editable: true,
  },
  catalogue: [OP_LIST, OP_CREATE, OP_GET],
  warnings: [{ field: 'paths', message: 'Operation is missing an operationId' }],
  parse_status: 'valid_with_warnings',
  catalogue_count: 3,
  exposed_count: 0,
}

interface HookState {
  list: any[]
  detail: any | null
  versions: any[]
  versionDetail: any | null
  sessions: ApiSession[]
}

let state: HookState
let createMutate: ReturnType<typeof vi.fn>
let updateMutate: ReturnType<typeof vi.fn>
let updateOpsMutate: ReturnType<typeof vi.fn>
let importMutate: ReturnType<typeof vi.fn>
let activateIntegrationMutate: ReturnType<typeof vi.fn>
let deactivateMutate: ReturnType<typeof vi.fn>

function buttonWithText(scope: HTMLElement, text: string): HTMLElement {
  const button = Array.from(scope.querySelectorAll('button')).find(
    (el) => el.textContent === text,
  ) as HTMLElement | undefined
  if (!button) throw new Error(`No button with text ${text}`)
  return button
}

function installHookMocks() {
  createMutate = vi.fn().mockResolvedValue(CREATED_INTEGRATION)
  updateMutate = vi.fn().mockResolvedValue({ ...CREATED_INTEGRATION, name: 'Zendesk Support' })
  updateOpsMutate = vi.fn().mockResolvedValue({
    version_id: 'v1',
    version_number: 1,
    version_status: 'draft',
    editable: true,
    exposed_count: 1,
    catalogue_count: 3,
  })
  importMutate = vi.fn().mockResolvedValue(IMPORT_RESULT)
  activateIntegrationMutate = vi.fn().mockResolvedValue({
    integration_id: 'new-int',
    status: 'active',
    active_version: {
      id: 'v1',
      version_number: 1,
      status: 'active',
      catalogue_count: 3,
      exposed_count: 1,
    },
  })
  deactivateMutate = vi.fn().mockResolvedValue({ integration_id: 'int-1', status: 'inactive' })

  vi.mocked(useApiIntegrations).mockImplementation(
    () => ({ data: state.list, isLoading: false, error: null }) as any,
  )
  vi.mocked(useApiIntegration).mockImplementation(
    (id) =>
      ({
        data: id && state.detail ? state.detail : undefined,
        isLoading: false,
        error: null,
      }) as any,
  )
  vi.mocked(useApiIntegrationVersions).mockImplementation(
    (id) => ({ data: id ? state.versions : undefined, isLoading: false, error: null }) as any,
  )
  vi.mocked(useApiIntegrationVersion).mockImplementation(
    (id, versionId) =>
      ({
        data:
          id && versionId && state.versionDetail && state.versionDetail.id === versionId
            ? state.versionDetail
            : undefined,
        isLoading: false,
        error: null,
      }) as any,
  )
  vi.mocked(useApiIntegrationSessions).mockImplementation(
    (id) => ({ data: id ? state.sessions : undefined, isLoading: false, error: null }) as any,
  )
  vi.mocked(useCreateApiIntegration).mockReturnValue({
    mutateAsync: createMutate,
    isPending: false,
  } as any)
  vi.mocked(useUpdateApiIntegration).mockReturnValue({
    mutateAsync: updateMutate,
    isPending: false,
  } as any)
  vi.mocked(useUpdateApiVersionOperations).mockReturnValue({
    mutateAsync: updateOpsMutate,
    isPending: false,
  } as any)
  vi.mocked(useImportApiSpec).mockReturnValue({
    mutateAsync: importMutate,
    isPending: false,
  } as any)
  vi.mocked(useActivateApiIntegration).mockReturnValue({
    mutateAsync: activateIntegrationMutate,
    isPending: false,
  } as any)
  vi.mocked(useDeactivateApiIntegration).mockReturnValue({
    mutateAsync: deactivateMutate,
    isPending: false,
  } as any)
  vi.mocked(useCreateApiSession).mockReturnValue({
    mutateAsync: vi.fn(),
    isPending: false,
  } as any)
  vi.mocked(useUpdateApiSession).mockReturnValue({
    mutateAsync: vi.fn(),
    isPending: false,
  } as any)
  vi.mocked(useDeleteApiSession).mockReturnValue({
    mutateAsync: vi.fn(),
    isPending: false,
  } as any)
  vi.mocked(useActivateApiVersion).mockReturnValue({
    mutateAsync: vi.fn(),
    isPending: false,
  } as any)
}

function renderWizard(mode: 'create' | 'edit', integrationId = 'int-1') {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  })
  const route = mode === 'create' ? '/api-integrations/new' : `/api-integrations/${integrationId}/edit`
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route
            path="/api-integrations/new"
            element={<ApiIntegrationWizard mode="create" />}
          />
          <Route
            path="/api-integrations/:integrationId/edit"
            element={<ApiIntegrationWizard mode="edit" />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  state = { list: [], detail: null, versions: [], versionDetail: null, sessions: [] }
  installHookMocks()
})

function closeHelpPopover() {
  const dialogs = screen.queryAllByRole('dialog')
  if (dialogs.length > 0) {
    fireEvent.keyDown(dialogs[dialogs.length - 1], { key: 'Escape' })
  }
}

describe('ApiIntegrationWizard — basic info validation', () => {
  it('shows required errors, auto-suggests the slug and previews the tool namespace', async () => {
    renderWizard('create')

    expect(screen.getByText('Create API Integration')).toBeInTheDocument()
    // Step 2+ are locked until basic info is saved
    expect(screen.getByRole('button', { name: /Import specification/ })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('Name is required.')).toBeInTheDocument()
    expect(screen.getByText('Slug is required.')).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    const slugInput = screen.getByLabelText(/^Slug/) as HTMLInputElement
    expect(slugInput.value).toBe('zendesk-support')
    expect(screen.getByText(/Tool names: zendesk-support____<operation>/)).toBeInTheDocument()
  })

  it('validates slug pattern, reserved prefixes and duplicates inline', async () => {
    state.list = [{ id: 'existing-int', name: 'Existing', slug: 'existing', status: 'active' }]
    renderWizard('create')
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'New API' } })

    const slugInput = screen.getByLabelText(/^Slug/)

    fireEvent.change(slugInput, { target: { value: 'bad slug!' } })
    expect(
      await screen.findByText('Use lowercase letters, numbers and hyphens only.'),
    ).toBeInTheDocument()

    fireEvent.change(slugInput, { target: { value: 'cc' } })
    expect(
      await screen.findByText(
        'This prefix is reserved by the platform. Choose a different slug.',
      ),
    ).toBeInTheDocument()

    fireEvent.change(slugInput, { target: { value: 'existing' } })
    expect(
      await screen.findByText(
        'An API integration with this slug already exists in this workspace.',
      ),
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('displays a server-side basic-info save error inline and stays on step 1', async () => {
    createMutate.mockRejectedValueOnce({
      response: { data: { detail: { message: 'Slug is already reserved by another integration' } } },
    })
    renderWizard('create')
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))

    expect(
      await screen.findByText('Slug is already reserved by another integration'),
    ).toBeInTheDocument()
    expect(screen.getByText('Basic information')).toBeInTheDocument()
  })
})

describe('ApiIntegrationWizard — create flow, import & curation', () => {
  it('creates the draft, rejects an invalid spec without losing work, then imports a valid spec and shows metadata/warnings', async () => {
    importMutate
      .mockRejectedValueOnce({
        response: {
          data: {
            detail: {
              error: 'spec_invalid',
              message: 'Specification invalid',
              problems: [
                {
                  field: 'openapi',
                  problem: 'Swagger 2.0 is not supported',
                  remedy: 'Use OpenAPI 3.x',
                },
              ],
            },
          },
        },
      })
      .mockResolvedValueOnce(IMPORT_RESULT)
    renderWizard('create')

    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: 'Support tickets API' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))

    await waitFor(() =>
      expect(createMutate).toHaveBeenCalledWith({
        name: 'Zendesk Support',
        slug: 'zendesk-support',
        description: 'Support tickets API',
      }),
    )
    expect(await screen.findByText('Import API specification')).toBeInTheDocument()

    // Invalid import -> actionable error, entered work preserved, step stays.
    const specInput = screen.getByLabelText('Specification document') as HTMLTextAreaElement
    fireEvent.change(specInput, { target: { value: INVALID_SPEC } })
    fireEvent.click(screen.getByRole('button', { name: 'Import Specification' }))

    expect(
      await screen.findByText('Specification could not be imported'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/openapi: Swagger 2\.0 is not supported Use OpenAPI 3\.x/),
    ).toBeInTheDocument()
    expect((screen.getByLabelText('Specification document') as HTMLTextAreaElement).value).toBe(
      INVALID_SPEC,
    )
    // Importing can't advance without a version.
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('Import a specification before continuing.')).toBeInTheDocument()

    // Valid import -> version 1 snapshot with metadata and warnings.
    fireEvent.change(screen.getByLabelText('Specification document'), {
      target: { value: VALID_SPEC },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import Specification' }))
    expect(
      await screen.findByText('Specification imported as version 1'),
    ).toBeInTheDocument()
    expect(screen.getByText('Zendesk API')).toBeInTheDocument()
    expect(screen.getByText('1.0.0')).toBeInTheDocument()
    expect(screen.getByText('https://api.zendesk.com')).toBeInTheDocument()
    expect(screen.getByText('3 operation(s) found')).toBeInTheDocument()
    expect(
      screen.getByText('paths: Operation is missing an operationId'),
    ).toBeInTheDocument()
    // Imported step now shows a read-only snapshot (no import form).
    expect(screen.queryByLabelText('Specification document')).toBeNull()
    expect(importMutate).toHaveBeenCalledTimes(2)
    expect(importMutate.mock.calls[1][0]).toMatchObject({
      integrationId: 'new-int',
      content: VALID_SPEC,
    })
  })

  it('shows the full catalogue, filters/search, curates in place without creating a version, gates Next and preserves state across steps', async () => {
    renderWizard('create')
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('Import API specification')

    fireEvent.change(screen.getByLabelText('Specification document'), {
      target: { value: VALID_SPEC },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import Specification' }))
    await screen.findByText('Specification imported as version 1')

    // Step 3 is now reachable; Next goes to operations curation.
    expect(screen.getByRole('button', { name: /Select operations/ })).not.toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByPlaceholderText('Search operations by name, path or operation ID')).toBeInTheDocument()

    // Full catalogue persisted (all three operations visible, including hidden ones).
    expect(screen.getByText('List tickets')).toBeInTheDocument()
    expect(screen.getByText('Create ticket')).toBeInTheDocument()
    expect(screen.getByText('Get ticket')).toBeInTheDocument()
    expect(screen.getByText('0 exposed · 3 hidden · 3 in catalogue')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About operation curation' }))
    expect(
      await screen.findByText(
        'No version is active yet. Exposure changes are saved in version 1, but no tools are live until you activate it.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()

    // Filters
    fireEvent.click(screen.getByRole('button', { name: 'Exposed (0)' }))
    expect(screen.getByText('No operations match')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Not exposed (3)' }))
    expect(screen.getByText('List tickets')).toBeInTheDocument()
    expect(screen.getByText('Create ticket')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'All (3)' }))

    // Search
    const search = screen.getByPlaceholderText('Search operations by name, path or operation ID')
    fireEvent.change(search, { target: { value: 'create' } })
    expect(screen.getByText('Create ticket')).toBeInTheDocument()
    expect(screen.queryByText('List tickets')).toBeNull()
    fireEvent.change(search, { target: { value: '' } })

    // Prerequisite: at least one exposed operation before continuing.
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(
      await screen.findByText('Select at least one operation to expose as a tool.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Sessions')).toBeNull()

    // Toggle exposure + edit curated description (overrides API description).
    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose List tickets' }))
    expect(screen.getByText('1 exposed · 2 hidden · 3 in catalogue')).toBeInTheDocument()
    const descriptionFields = screen.getAllByLabelText('Tool description (shown to agents)')
    fireEvent.change(descriptionFields[0], {
      target: { value: 'List support tickets for the agent' },
    })
    expect(
      screen.getByText('Effective description: List support tickets for the agent'),
    ).toBeInTheDocument()

    // Next persists in-place curation to the editable version (never creates a version).
    // There is no duplicate "Save curation" action next to Next.
    expect(screen.queryByRole('button', { name: 'Save curation' })).toBeNull()
    fireEvent.blur(descriptionFields[0])
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(updateOpsMutate).toHaveBeenCalledTimes(1))
    const curationCall = updateOpsMutate.mock.calls[0][0]
    expect(curationCall.integrationId).toBe('new-int')
    expect(curationCall.versionId).toBe('v1')
    expect(curationCall.operations).toHaveLength(3)
    expect(curationCall.operations).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          operation_key: 'listTickets',
          operation_id: 'listTickets',
          is_selected: true,
          curated_description: 'List support tickets for the agent',
        }),
        expect.objectContaining({ operation_key: 'createTicket', is_selected: false }),
        expect.objectContaining({ operation_key: 'getTicket', is_selected: false }),
      ]),
    )

    // Step 4 sessions
    expect(await screen.findByText('Sessions')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About sessions' }))
    expect(
      await screen.findByText(
        'Sessions belong to the integration and are shared across all versions. Switching versions never changes sessions or credentials.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()
    expect(screen.getByText('No sessions yet.')).toBeInTheDocument()

    // Step 5 review
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByRole('heading', { name: 'Review & finish' })).toBeInTheDocument()
    expect(screen.getByText(/Zendesk Support/)).toBeInTheDocument()
    expect(screen.getByText('zendesk-support____<operation>')).toBeInTheDocument()
    expect(screen.getByText('3 imported · 1 selected')).toBeInTheDocument()
    expect(screen.getByText('Exposed tools (1)')).toBeInTheDocument()
    expect(screen.getByText('List support tickets for the agent')).toBeInTheDocument()
    expect(screen.getByText('Sessions (0)')).toBeInTheDocument()
    expect(
      screen.getByText(
        /No sessions configured — the API will be called without credentials unless the backend requires one\./,
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About review and activation' }))
    expect(
      await screen.findByText(/Nothing is exposed until you activate/),
    ).toBeInTheDocument()
    closeHelpPopover()
    expect(screen.getByRole('button', { name: 'Save as Draft' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Activate Integration' })).toBeInTheDocument()

    // Navigate back across all steps: entered work is preserved.
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByText('Sessions')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByPlaceholderText('Search operations by name, path or operation ID')).toBeInTheDocument()
    // Curation state preserved
    expect(screen.getByRole('checkbox', { name: 'Expose List tickets' })).toBeChecked()
    expect(
      (screen.getAllByLabelText('Tool description (shown to agents)')[0] as HTMLTextAreaElement)
        .value,
    ).toBe('List support tickets for the agent')
    // Step 2 snapshot preserved
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByText('Specification imported as version 1')).toBeInTheDocument()
    // Step 1 basic info preserved
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect((screen.getByLabelText(/^Name/) as HTMLInputElement).value).toBe('Zendesk Support')
    expect((screen.getByLabelText(/^Slug/) as HTMLInputElement).value).toBe('zendesk-support')
    // Stepper remains non-linear: jump straight back to review
    fireEvent.click(screen.getByRole('button', { name: /Review & finish/ }))
    expect(await screen.findByRole('heading', { name: 'Review & finish' })).toBeInTheDocument()
  })

  it('opens the activation confirmation from review and navigates to the list on success', async () => {
    renderWizard('create')
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('Import API specification')
    fireEvent.change(screen.getByLabelText('Specification document'), {
      target: { value: VALID_SPEC },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import Specification' }))
    await screen.findByText('Specification imported as version 1')
    // Jump via stepper to operations
    fireEvent.click(screen.getByRole('button', { name: /Select operations/ }))
    await screen.findByPlaceholderText('Search operations by name, path or operation ID')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose List tickets' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('Sessions')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByRole('heading', { name: 'Review & finish' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Activate Integration' }))

    const dialog = await screen.findByRole('dialog', { name: /Activate integration\?/ })
    expect(within(dialog).getByText('Operations')).toBeInTheDocument()
    expect(within(dialog).getByText('1 exposed / 3')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'About activation' }))
    expect(
      await screen.findByText(
        'Activating makes this integration’s exposed operations live for skills and agents. Existing skill bindings and permission grants are preserved; sessions are shared and unchanged.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()
    fireEvent.click(buttonWithText(dialog, 'Activate Integration'))

    await waitFor(() =>
      expect(activateIntegrationMutate).toHaveBeenCalledWith({ integrationId: 'new-int' }),
    )
    await waitFor(() =>
      expect(mockNavigate).toHaveBeenCalledWith('/api-integrations'),
    )
  })

  it('displays activation errors on the review step and stays draft', async () => {
    activateIntegrationMutate.mockResolvedValueOnce({
      integration_id: 'new-int',
      status: 'draft',
      errors: ['No active session with the required credentials'],
    })
    renderWizard('create')
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('Import API specification')
    fireEvent.change(screen.getByLabelText('Specification document'), {
      target: { value: VALID_SPEC },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import Specification' }))
    await screen.findByText('Specification imported as version 1')
    fireEvent.click(screen.getByRole('button', { name: /Select operations/ }))
    await screen.findByPlaceholderText('Search operations by name, path or operation ID')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose List tickets' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('Sessions')
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByRole('heading', { name: 'Review & finish' })

    fireEvent.click(screen.getByRole('button', { name: 'Activate Integration' }))
    const dialog = await screen.findByRole('dialog', { name: /Activate integration\?/ })
    fireEvent.click(buttonWithText(dialog, 'Activate Integration'))

    await waitFor(() =>
      expect(
        within(dialog).getByText('No active session with the required credentials'),
      ).toBeInTheDocument(),
    )
    expect(mockNavigate).not.toHaveBeenCalled()

    // Closing keeps the wizard mounted; the structured error is shown on review.
    fireEvent.click(buttonWithText(dialog, 'Cancel'))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(await screen.findByText('Cannot activate this integration')).toBeInTheDocument()
    expect(screen.getByText('No active session with the required credentials')).toBeInTheDocument()
  })

  it('save as draft persists basic info and curation and returns to the list', async () => {
    renderWizard('create')
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('Import API specification')
    fireEvent.change(screen.getByLabelText('Specification document'), {
      target: { value: VALID_SPEC },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import Specification' }))
    await screen.findByText('Specification imported as version 1')
    fireEvent.click(screen.getByRole('button', { name: /Select operations/ }))
    await screen.findByPlaceholderText('Search operations by name, path or operation ID')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose List tickets' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('Sessions')
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByRole('heading', { name: 'Review & finish' })

    fireEvent.click(screen.getByRole('button', { name: 'Save as Draft' }))
    await waitFor(() =>
      expect(updateMutate).toHaveBeenCalledWith({
        integrationId: 'new-int',
        payload: { name: 'Zendesk Support', slug: 'zendesk-support', description: null },
      }),
    )
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/api-integrations'))
  })
})

describe('ApiIntegrationWizard — edit mode (read-only snapshot & in-place saves)', () => {
  function setupEditActive() {
    state.list = [
      { id: 'int-1', name: 'Zendesk Support', slug: 'zendesk-support', status: 'active' },
    ]
    state.detail = {
      id: 'int-1',
      name: 'Zendesk Support',
      slug: 'zendesk-support',
      description: 'Support tickets API',
      status: 'active',
      kind: 'api',
      active_version_id: 'v1',
      active_version_number: 1,
      active_version: {
        id: 'v1',
        version_number: 1,
        status: 'active',
        spec_title: 'Zendesk API',
        spec_version: '1.0.0',
        base_url: 'https://api.zendesk.com',
        catalogue_count: 3,
        exposed_count: 1,
        editable: true,
      },
      versions: [
        {
          id: 'v1',
          version_number: 1,
          status: 'active',
          spec_title: 'Zendesk API',
          spec_version: '1.0.0',
          base_url: 'https://api.zendesk.com',
          catalogue_count: 3,
          exposed_count: 1,
          editable: true,
        },
      ],
      catalogue_version_id: 'v1',
      catalogue: [OP_LIST, OP_CREATE, OP_GET].map((op, index) => ({
        ...op,
        is_selected: index === 0,
      })),
      editable_version: {
        id: 'v1',
        version_number: 1,
        status: 'active',
        catalogue_count: 3,
        exposed_count: 1,
        editable: true,
      },
      session_count: 1,
    }
    state.versions = [
      {
        id: 'v1',
        version_number: 1,
        status: 'active',
        spec_title: 'Zendesk API',
        spec_version: '1.0.0',
        base_url: 'https://api.zendesk.com',
        catalogue_count: 3,
        exposed_count: 1,
        editable: true,
      },
    ]
    state.versionDetail = {
      ...state.versions[0],
      operations: [OP_LIST, OP_CREATE, OP_GET].map((op, index) => ({
        ...op,
        is_selected: index === 0,
      })),
    }
    state.sessions = [
      {
        id: 's-1',
        name: 'Production',
        auth_type: 'api_key',
        is_active: true,
        is_default: true,
        credentials_configured: true,
        credential_config: { in: 'header', name: 'X-API-Key' },
      },
    ]
  }

  it('pre-populates all steps, shows a read-only spec snapshot with an Upgrade entry and never overwrites the spec', async () => {
    setupEditActive()
    renderWizard('edit')
    expect(await screen.findByText('Edit API Integration')).toBeInTheDocument()
    // Hydrated basic info; slug disabled for an active integration.
    expect((screen.getByLabelText(/^Name/) as HTMLInputElement).value).toBe('Zendesk Support')
    const slugInput = screen.getByLabelText(/^Slug/) as HTMLInputElement
    expect(slugInput.value).toBe('zendesk-support')
    expect(slugInput).toBeDisabled()

    // Step 2: read-only snapshot with warnings/metadata and an Upgrade entry; no upload/import.
    fireEvent.click(screen.getByRole('button', { name: /Import specification/ }))
    expect(await screen.findByText('API specification')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About specification import' }))
    expect(
      await screen.findByText(
        'This specification is a versioned snapshot. Editing this integration updates operations and tool descriptions in place — it does not replace the specification.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Version 1')).toBeInTheDocument()
    expect(screen.getByText('Zendesk API')).toBeInTheDocument()
    expect(screen.getByText('1.0.0')).toBeInTheDocument()
    expect(screen.getByText('https://api.zendesk.com')).toBeInTheDocument()
    expect(
      screen.getByText(
        'To import a newer OpenAPI document, use Upgrade specification →. It shows only changed operations, saves a new version and asks before activating it.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()
    expect(screen.queryByLabelText('Specification document')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Import Specification' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /Upgrade specification/ }))
    expect(mockNavigate).toHaveBeenCalledWith('/api-integrations/int-1/upgrade')

    // Step 3 rehydrates the persisted catalogue.
    fireEvent.click(screen.getByRole('button', { name: /Select operations/ }))
    expect(await screen.findByPlaceholderText('Search operations by name, path or operation ID')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Expose List tickets' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Expose Create ticket' })).not.toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'About operation curation' }))
    expect(
      await screen.findByText(
        'Changes apply immediately to the active version. Hiding an operation makes its tool unavailable while preserving existing skill bindings and permission grants.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()

    // Step 4 shows the integration-level sessions (shared across versions).
    fireEvent.click(screen.getByRole('button', { name: /Configure sessions/ }))
    expect(await screen.findByText('Production')).toBeInTheDocument()
    expect(screen.getByText('1 session(s) configured')).toBeInTheDocument()

    // Step 5 active edit shows Save Changes (not Activate) and the edit-active notice.
    fireEvent.click(screen.getByRole('button', { name: /Review & finish/ }))
    expect(await screen.findByRole('heading', { name: 'Review & finish' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About review and activation' }))
    expect(
      await screen.findByText('Saving updates the current version in place'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Exposure and tool-description changes update version 1 directly/),
    ).toBeInTheDocument()
    closeHelpPopover()
    expect(screen.getByRole('button', { name: 'Save Changes' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Deactivate Integration' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Activate Integration' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save as Draft' })).toBeNull()
  })

  it('saves changes to the active integration in place without creating a version', async () => {
    setupEditActive()
    renderWizard('edit')
    await screen.findByText('Edit API Integration')
    await waitFor(() =>
      expect((screen.getByLabelText(/^Name/) as HTMLInputElement).value).toBe('Zendesk Support'),
    )

    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Zendesk Support v2' } })
    fireEvent.click(screen.getByRole('button', { name: /Select operations/ }))
    await screen.findByPlaceholderText('Search operations by name, path or operation ID')
    // Expose Create ticket in place on the active version.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Expose Create ticket' }))
    fireEvent.click(screen.getByRole('button', { name: /Review & finish/ }))
    await screen.findByRole('heading', { name: 'Review & finish' })
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }))

    await waitFor(() =>
      expect(updateMutate).toHaveBeenCalledWith({
        integrationId: 'int-1',
        payload: { name: 'Zendesk Support v2', description: 'Support tickets API' },
      }),
    )
    await waitFor(() => expect(updateOpsMutate).toHaveBeenCalledTimes(1))
    const call = updateOpsMutate.mock.calls[0][0]
    expect(call.integrationId).toBe('int-1')
    expect(call.versionId).toBe('v1')
    expect(call.operations).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ operation_key: 'listTickets', is_selected: true }),
        expect.objectContaining({ operation_key: 'createTicket', is_selected: true }),
        expect.objectContaining({ operation_key: 'getTicket', is_selected: false }),
      ]),
    )
    expect(createMutate).not.toHaveBeenCalled()
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/api-integrations'))
  })

  it('shows a deactivate action for an active integration and calls the deactivation mutation', async () => {
    setupEditActive()
    renderWizard('edit')
    await screen.findByText('Edit API Integration')
    fireEvent.click(screen.getByRole('button', { name: /Review & finish/ }))
    await screen.findByRole('heading', { name: 'Review & finish' })
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Integration' }))

    await waitFor(() =>
      expect(deactivateMutate).toHaveBeenCalledWith({ integrationId: 'int-1' }),
    )
    expect(
      await screen.findByText(
        'Integration deactivated — its tools are no longer available to agents.',
      ),
    ).toBeInTheDocument()
  })

  it('reopens a draft integration with its persisted operations and sessions pre-populated', async () => {
    state.list = [{ id: 'int-1', name: 'Draft API', slug: 'draft-api', status: 'draft' }]
    state.detail = {
      id: 'int-1',
      name: 'Draft API',
      slug: 'draft-api',
      description: 'Draft integration',
      status: 'draft',
      kind: 'api',
      versions: [
        {
          id: 'v1',
          version_number: 1,
          status: 'draft',
          spec_title: 'Draft Spec',
          spec_version: '0.1.0',
          base_url: 'https://draft.example.com',
          catalogue_count: 3,
          exposed_count: 1,
          editable: true,
        },
      ],
      editable_version: {
        id: 'v1',
        version_number: 1,
        status: 'draft',
        catalogue_count: 3,
        exposed_count: 1,
        editable: true,
      },
    }
    state.versions = state.detail.versions
    state.versionDetail = {
      ...state.detail.versions[0],
      operations: [OP_LIST, OP_CREATE, OP_GET].map((op, index) => ({
        ...op,
        is_selected: index === 0,
      })),
    }
    state.sessions = []

    renderWizard('edit')
    expect(await screen.findByText('Edit API Integration')).toBeInTheDocument()
    await waitFor(() =>
      expect((screen.getByLabelText(/^Name/) as HTMLInputElement).value).toBe('Draft API'),
    )
    // Step 2 is a snapshot with Upgrade; step 3 has persisted ops.
    fireEvent.click(screen.getByRole('button', { name: /Select operations/ }))
    expect(await screen.findByPlaceholderText('Search operations by name, path or operation ID')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Expose List tickets' })).toBeChecked()
    expect(screen.getByText('1 exposed · 2 hidden · 3 in catalogue')).toBeInTheDocument()

    // Draft review shows Save as Draft + Activate Integration.
    fireEvent.click(screen.getByRole('button', { name: /Review & finish/ }))
    expect(await screen.findByRole('heading', { name: 'Review & finish' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save as Draft' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Activate Integration' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Deactivate Integration' })).toBeNull()
  })
})
