/**
 * Concise upgrade screen, version activation prompt and help dialog — S120.
 *
 * Uses real hooks against a stateful mocked `apiClient`. Covers invalid
 * candidate rejection, changed-only comparison with fact labels, candidate
 * operation controls, save-only-when-changed / "No changes", collision and
 * invalid save errors, the post-save activation prompt (Activate / Not now),
 * decline leaving the active version serving, activation dialog content
 * (zero-exposed warning + preserved bindings/sessions note) and the help
 * dialog with a concise page check.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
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

import { ApiSpecUpgradePage } from '../pages/api-integrations/ApiSpecUpgradePage'
import { VersionActivationDialog } from '../pages/api-integrations/VersionActivationDialog'
import type { ApiIntegrationVersionSummary } from '../types'

const VALID_SPEC = JSON.stringify({ openapi: '3.0.0', info: { title: 'Petstore', version: '3.0.0' } })
const INVALID_SPEC = '{"swagger":"2.0","info":{"title":"Old","version":"1.0.0"}}'

const V2_SUMMARY: ApiIntegrationVersionSummary = {
  id: 'v2',
  version_number: 2,
  status: 'active',
  spec_title: 'Petstore',
  spec_version: '2.0.0',
  base_url: 'https://api.example.com',
  source_url: 'https://specs.example.test/petstore.json',
  catalogue_count: 3,
  exposed_count: 2,
  created_by_id: 'User Carol',
  created_at: '2026-11-10T10:00:00Z',
  activated_by_id: 'User Alice',
  activated_at: '2026-11-11T10:00:00Z',
  editable: true,
}

const V3_SAVED: ApiIntegrationVersionSummary = {
  id: 'v3',
  version_number: 3,
  status: 'draft',
  spec_title: 'Petstore',
  spec_version: '3.0.0',
  base_url: 'https://api.example.com/v3',
  catalogue_count: 3,
  exposed_count: 2,
  created_by_id: 'User Carol',
  created_at: '2026-12-01T10:00:00Z',
  editable: true,
}

const COMPARE_RESULT = {
  base_version_id: 'v2',
  base_version_number: 2,
  candidate: {
    source_format: 'json',
    spec_title: 'Petstore',
    spec_version: '3.0.0',
    base_url: 'https://api.example.com/v3',
    content_hash: 'abc123',
    parse_status: 'valid',
    warnings: [],
  },
  warnings: [],
  changed_operations: [
    {
      operation_key: 'newOp',
      change_type: 'added',
      tool_name: 'zendesk____newOp',
      method: 'post',
      path: '/pets-new',
      summary: 'Create pet',
      api_description: 'Create a pet',
      changes: [],
    },
    {
      operation_key: 'oldOp',
      change_type: 'removed',
      tool_name: 'zendesk____oldOp',
      method: 'get',
      path: '/old',
      summary: 'Old operation',
      api_description: null,
      changes: [],
    },
    {
      operation_key: 'listPets',
      change_type: 'modified',
      tool_name: 'zendesk____listPets',
      method: 'get',
      path: '/pets',
      summary: 'List pets',
      api_description: 'List pets desc',
      changes: ['path', 'response_schema'],
    },
  ],
  counts: { added: 1, removed: 1, modified: 1, unchanged: 1, changed: 3, total_candidate: 3, total_base: 3 },
  candidate_catalogue: [
    {
      operation_key: 'listPets',
      operation_id: 'listPets',
      method: 'get',
      path: '/pets',
      summary: 'List pets',
      tool_name: 'zendesk____listPets',
      is_selected: true,
      curated_description: 'Curated list pets',
      api_description: 'List pets desc',
      effective_description: 'Curated list pets',
      input_schema: {},
      change_type: 'modified',
      changes: ['path', 'response_schema'],
    },
    {
      operation_key: 'newOp',
      operation_id: 'newOp',
      method: 'post',
      path: '/pets-new',
      summary: 'Create pet',
      tool_name: 'zendesk____newOp',
      is_selected: false,
      curated_description: null,
      api_description: 'Create a pet',
      effective_description: 'Create a pet',
      input_schema: {},
      change_type: 'added',
      changes: [],
    },
    {
      operation_key: 'unchangedOp',
      operation_id: 'unchangedOp',
      method: 'get',
      path: '/kept',
      summary: 'Unchanged thing',
      tool_name: 'zendesk____unchangedOp',
      is_selected: true,
      curated_description: null,
      api_description: 'Kept',
      effective_description: 'Kept',
      input_schema: {},
      change_type: 'unchanged',
      changes: [],
    },
  ],
}

let postCalls: Array<{ url: string; body: any }>
let compareImpl: (body: any) => Promise<unknown>
let saveImpl: (body: any) => Promise<unknown>
let activateImpl: (versionId: string) => Promise<unknown>


function buttonWithText(scope: HTMLElement, text: string): HTMLElement {
  const button = Array.from(scope.querySelectorAll('button')).find(
    (el) => el.textContent === text,
  )
  if (!button) throw new Error(`No button with text ${text}`)
  return button as HTMLElement
}

function installMocks() {
  postCalls = []
  compareImpl = async () => ({ data: COMPARE_RESULT })
  saveImpl = async () => ({
    data: { changed: true, message: 'Version created.', version: V3_SAVED },
  })
  activateImpl = async (versionId: string) => ({
    data: {
      integration_id: 'int-1',
      active_version_id: versionId,
      active_version_number: 3,
      activated_version: { ...V3_SAVED, status: 'active', exposed_count: 2 },
      demoted_version: V2_SUMMARY,
      integration_status: 'active',
      exposed_count: 2,
      catalogue_count: 3,
    },
  })

  apiClientMock.get.mockImplementation(async (url: string) => {
    if (url === '/api-integrations/int-1') {
      return {
        data: {
          id: 'int-1',
          name: 'Zendesk Support',
          slug: 'zendesk',
          status: 'active',
          active_version_id: 'v2',
          active_version_number: 2,
          active_version: V2_SUMMARY,
          versions: [V2_SUMMARY],
          version_count: 1,
          exposed_count: 2,
          catalogue_count: 3,
          session_count: 1,
        },
      }
    }
    if (url === '/api-integrations/int-1/versions') {
      return { data: [V2_SUMMARY] }
    }
    throw new Error(`Unexpected GET ${url}`)
  })

  apiClientMock.post.mockImplementation(async (url: string, body: any) => {
    postCalls.push({ url, body })
    if (url === '/api-integrations/int-1/versions/compare') {
      return compareImpl(body)
    }
    if (url === '/api-integrations/int-1/versions') {
      return saveImpl(body)
    }
    if (url === '/api-integrations/spec-fetch') {
      return {
        data: {
          content: VALID_SPEC,
          source_url: body?.url ?? 'https://specs.example.test/petstore.json',
          source_format: 'json',
        },
      }
    }
    const activateMatch = url.match(/^\/api-integrations\/int-1\/versions\/([^/]+)\/activate$/)
    if (activateMatch) {
      return activateImpl(activateMatch[1])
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
      <MemoryRouter initialEntries={['/api-integrations/int-1/upgrade']}>
        <Routes>
          <Route path="/api-integrations/:integrationId/upgrade" element={children} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

function renderPage() {
  return render(<ApiSpecUpgradePage />, { wrapper })
}

async function waitForSource() {
  await screen.findByText('Upgrade specification')
  // Current active version metadata is loaded
  await waitFor(() =>
    expect(screen.getByText(/Current: Petstore v2\.0\.0/)).toBeInTheDocument(),
  )
}

async function compareValidSpec() {
  const input = screen.getByLabelText('OpenAPI specification') as HTMLTextAreaElement
  fireEvent.change(input, { target: { value: VALID_SPEC } })
  fireEvent.click(screen.getByRole('button', { name: 'Compare & continue' }))
  await screen.findByText('Changed operations')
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

describe('ApiSpecUpgradePage — source & invalid candidate', () => {
  it('shows the current active version metadata and a concise page with help only behind the icon', async () => {
    renderPage()
    await waitForSource()

    expect(
      screen.getByText('Current: Petstore v2.0.0 · Version 2 · https://api.example.com'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'Zendesk Support · zendesk — active version 2 · current Petstore v2.0.0.',
      ),
    ).toBeInTheDocument()
    // The saved source URL is prefilled, so retrieval/compare is available immediately.
    expect(screen.getByRole('button', { name: 'Compare & continue' })).not.toBeDisabled()

    // Complex explanations are not rendered inline — only behind help.
    expect(screen.queryByText('Versions are snapshots.')).toBeNull()
    expect(screen.queryByText('Activation is the cutover.')).toBeNull()
    expect(screen.queryByText(/Rollback/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'How versions work' })).toBeInTheDocument()
  })

  it('rejects an invalid candidate, keeps the current version untouched and preserves entered spec text', async () => {
    compareImpl = async () => {
      throw {
        response: {
          data: {
            detail: {
              error: 'spec_invalid',
              message: 'Specification rejected',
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
      }
    }
    renderPage()
    await waitForSource()

    const input = screen.getByLabelText('OpenAPI specification') as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: INVALID_SPEC } })
    fireEvent.click(screen.getByRole('button', { name: 'Compare & continue' }))

    expect(
      await screen.findByText('Specification rejected — the current version is unchanged'),
    ).toBeInTheDocument()
    expect(screen.getByText(/Swagger 2\.0 is not supported/)).toBeInTheDocument()
    // No candidate state was created.
    expect(screen.queryByText('Changed operations')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save Upgrade' })).toBeNull()
    // Current version metadata is untouched.
    expect(screen.getByText(/Current: Petstore v2\.0\.0/)).toBeInTheDocument()
    // Entered work (spec text) is preserved.
    expect((screen.getByLabelText('OpenAPI specification') as HTMLTextAreaElement).value).toBe(
      INVALID_SPEC,
    )

    // Editing the spec clears the rejection message.
    fireEvent.change(screen.getByLabelText('OpenAPI specification'), {
      target: { value: VALID_SPEC },
    })
    expect(
      screen.queryByText('Specification rejected — the current version is unchanged'),
    ).toBeNull()
  })
})

describe('ApiSpecUpgradePage — concise comparison & candidate controls', () => {
  it('renders only changed operations with fact labels and counts (unchanged excluded)', async () => {
    renderPage()
    await waitForSource()
    await compareValidSpec()

    expect(screen.getByText('Operations for version 3')).toBeInTheDocument()
    // Concise changed-only list
    expect(screen.getByText('1 added')).toBeInTheDocument()
    expect(screen.getByText('1 removed')).toBeInTheDocument()
    expect(screen.getByText('1 modified')).toBeInTheDocument()

    // Changed rows: added / removed / modified with paths and summaries
    expect(screen.getAllByText('Added').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Removed')).toBeInTheDocument()
    expect(screen.getByText('Modified')).toBeInTheDocument()
    expect(screen.getByText('/old')).toBeInTheDocument()
    expect(screen.getByText('Old operation')).toBeInTheDocument()
    expect(screen.getAllByText('/pets').length).toBeGreaterThanOrEqual(1)
    // Fact labels
    expect(screen.getByText('Path changed · Response schema changed')).toBeInTheDocument()
    expect(screen.getByText('New operation')).toBeInTheDocument()
    expect(screen.getByText('Not in new specification')).toBeInTheDocument()

    // Unchanged operation is not in the changed list (it only appears once in the candidate controls).
    expect(screen.getAllByText('Unchanged thing')).toHaveLength(1)
    expect(screen.getAllByText('Modified')).toHaveLength(1)

    // Compare request sent content + normalized JSON format, and created no version.
    const compareCall = postCalls.find((call) => call.url.endsWith('/versions/compare'))!
    expect(compareCall.body).toMatchObject({ content: VALID_SPEC, source_format: 'json' })
    expect(postCalls.filter((call) => call.url === '/api-integrations/int-1/versions')).toHaveLength(0)
  })

  it('provides normal candidate operation controls: added unexposed, filters/search/bulk, description editing', async () => {
    renderPage()
    await waitForSource()
    await compareValidSpec()

    // Added operation defaults to unexposed.
    const createPetSwitch = screen.getByRole('checkbox', { name: 'Expose Create pet' })
    expect(createPetSwitch).not.toBeChecked()
    expect(screen.getByText('2 exposed · 1 hidden · 3 in catalogue')).toBeInTheDocument()

    // Filters (assert against the candidate editor switches; the changed list
    // intentionally keeps showing every changed operation).
    fireEvent.click(screen.getByRole('button', { name: 'Not exposed (1)' }))
    expect(screen.getByRole('checkbox', { name: 'Expose Create pet' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Expose List pets' })).toBeNull()
    expect(screen.queryByRole('checkbox', { name: 'Expose Unchanged thing' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Exposed (2)' }))
    expect(screen.getByRole('checkbox', { name: 'Expose List pets' })).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Expose Unchanged thing' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Expose Create pet' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'All (3)' }))
    // Search
    const search = screen.getByPlaceholderText('Search operations by name, path or operation ID')
    fireEvent.change(search, { target: { value: 'kept' } })
    expect(screen.getByRole('checkbox', { name: 'Expose Unchanged thing' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Expose Create pet' })).toBeNull()
    fireEvent.change(search, { target: { value: '' } })

    // Bulk actions apply to shown operations
    fireEvent.click(screen.getByRole('button', { name: 'Expose all shown' }))
    expect(screen.getByText('3 exposed · 0 hidden · 3 in catalogue')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Expose Create pet' })).toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Hide all shown' }))
    expect(screen.getByText('0 exposed · 3 hidden · 3 in catalogue')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Expose List pets' })).not.toBeChecked()
    // Unexposed operations do not render description editors.
    expect(screen.queryByLabelText('Tool description')).toBeNull()

    // Expose all again — description editing returns with carried-forward descriptions.
    fireEvent.click(screen.getByRole('button', { name: 'Expose all shown' }))
    expect(screen.getByText('3 exposed · 0 hidden · 3 in catalogue')).toBeInTheDocument()
    expect(screen.getByText('Effective description: Curated list pets')).toBeInTheDocument()
    const descriptions = screen.getAllByLabelText('Tool description')
    // Order: listPets, newOp, unchangedOp
    fireEvent.change(descriptions[1], { target: { value: 'Creates a pet record' } })
    expect(screen.getByText('Effective description: Creates a pet record')).toBeInTheDocument()

    // No per-operation approval workflow controls exist.
    expect(screen.queryByRole('button', { name: /approve|reject|accept/i })).toBeNull()
    expect(screen.queryByText(/per-operation approval/i)).toBeNull()
  })

  it('can return to the source step with the pasted specification preserved', async () => {
    renderPage()
    await waitForSource()
    await compareValidSpec()

    fireEvent.click(screen.getByRole('button', { name: 'Choose different specification' }))
    expect(screen.queryByText('Changed operations')).toBeNull()
    expect((screen.getByLabelText('OpenAPI specification') as HTMLTextAreaElement).value).toBe(
      VALID_SPEC,
    )
  })
})

describe('ApiSpecUpgradePage — save, activation prompt, decline & errors', () => {
  it('saves a changed version and prompts Activate / Not now; declining leaves the active version unchanged', async () => {
    renderPage()
    await waitForSource()
    await compareValidSpec()

    fireEvent.click(screen.getByRole('button', { name: 'Save Upgrade' }))

    const dialog = await screen.findByRole('dialog', { name: /Activate version 3\?/ })
    expect(within(dialog).getByText('Zendesk Support')).toBeInTheDocument()
    expect(within(dialog).getByText('2 exposed / 3')).toBeInTheDocument()
    expect(within(dialog).getByText('User Carol')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'About activation' }))
    expect(
      await screen.findByText(
        'Activating makes this version’s exposed operations live for skills and agents. Existing skill bindings and permission grants are preserved; sessions are shared and unchanged.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()
    expect(within(dialog).getByText('Not now')).toBeInTheDocument()
    expect(within(dialog).getByText('Activate')).toBeInTheDocument()

    // Save payload carries the candidate spec + curation (never creates before explicit save).
    const saveCall = postCalls.find((call) => call.url === '/api-integrations/int-1/versions')!
    expect(saveCall.body).toMatchObject({ content: VALID_SPEC, source_format: 'json' })
    expect(saveCall.body.operations).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ operation_key: 'listPets', is_selected: true }),
        expect.objectContaining({ operation_key: 'newOp', is_selected: false }),
        expect.objectContaining({ operation_key: 'unchangedOp', is_selected: true }),
      ]),
    )
    expect(saveCall.body.operations).toHaveLength(3)

    // Decline: no activation call; new version saved as draft; active version still serving.
    fireEvent.click(buttonWithText(dialog, 'Not now'))
    await waitFor(() => expect(screen.queryByText('Activate version 3?')).toBeNull())
    expect(
      screen.getByText('Version 3 saved as Draft. Version 2 remains active.'),
    ).toBeInTheDocument()
    expect(postCalls.some((call) => call.url.endsWith('/activate'))).toBe(false)
    // Back on the source step with the active version still displayed as version 2.
    expect(screen.getByText(/Current: Petstore v2\.0\.0/)).toBeInTheDocument()
    expect(screen.getByText(/active version 2/)).toBeInTheDocument()
  })

  it('activates the saved version only when Activate is confirmed', async () => {
    renderPage()
    await waitForSource()
    await compareValidSpec()
    fireEvent.click(screen.getByRole('button', { name: 'Save Upgrade' }))

    const dialog = await screen.findByRole('dialog', { name: /Activate version 3\?/ })
    fireEvent.click(buttonWithText(dialog, 'Activate'))

    await waitFor(() =>
      expect(postCalls.some((call) => call.url === '/api-integrations/int-1/versions/v3/activate')).toBe(
        true,
      ),
    )
    await waitFor(() =>
      expect(
        screen.getByText('Version 3 activated — its 2 exposed operation(s) are live.'),
      ).toBeInTheDocument(),
    )
    expect(screen.queryByText('Activate version 3?')).toBeNull()
  })

  it('shows the activation error in the prompt and keeps the version unactivated', async () => {
    activateImpl = async () => {
      throw {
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
      }
    }
    renderPage()
    await waitForSource()
    await compareValidSpec()
    fireEvent.click(screen.getByRole('button', { name: 'Save Upgrade' }))

    const dialog = await screen.findByRole('dialog', { name: /Activate version 3\?/ })
    fireEvent.click(buttonWithText(dialog, 'Activate'))

    await waitFor(() =>
      expect(within(dialog).getByText('Permission Denied:')).toBeInTheDocument(),
    )
    const content = dialog.querySelector('.MuiDialogContent-root') as HTMLElement
    expect(content.firstElementChild?.textContent).toContain('Permission Denied:')
    // Dialog remains open; no activated notice.
    expect(screen.queryByText(/Version 3 activated/)).toBeNull()
  })

  it('shows "No changes — no new version was created" and skips the activation prompt', async () => {
    saveImpl = async () => ({
      data: { changed: false, message: 'No changes', version: null },
    })
    renderPage()
    await waitForSource()
    await compareValidSpec()

    fireEvent.click(screen.getByRole('button', { name: 'Save Upgrade' }))

    const noChangeNotices = await screen.findAllByText(
      'No changes — no new version was created',
    )
    expect(noChangeNotices.length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('The current version is unchanged.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(postCalls.some((call) => call.url.endsWith('/activate'))).toBe(false)
    // Still on the curate step with the candidate visible.
    expect(screen.getByText('Changed operations')).toBeInTheDocument()
  })

  it('displays a tool-name collision error from save and keeps the candidate state', async () => {
    saveImpl = async () => {
      throw {
        response: {
          data: {
            detail: {
              error: 'tool_name_collision',
              message: 'Tool name collision with existing tool zendesk____newOp',
            },
          },
        },
      }
    }
    renderPage()
    await waitForSource()
    await compareValidSpec()

    fireEvent.click(screen.getByRole('button', { name: 'Save Upgrade' }))

    expect(await screen.findByText('Could not save the upgrade')).toBeInTheDocument()
    expect(
      screen.getByText('Tool name collision with existing tool zendesk____newOp'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByText('Changed operations')).toBeInTheDocument()
    expect(postCalls.some((call) => call.url.endsWith('/activate'))).toBe(false)
  })

  it('displays structured invalid-save problems inline', async () => {
    saveImpl = async () => {
      throw {
        response: {
          data: {
            detail: {
              error: 'version_validation_failed',
              message: 'Specification invalid',
              problems: [{ problem: 'Operation path is missing', remedy: 'Provide a path.' }],
            },
          },
        },
      }
    }
    renderPage()
    await waitForSource()
    await compareValidSpec()
    fireEvent.click(screen.getByRole('button', { name: 'Save Upgrade' }))

    expect(await screen.findByText('Could not save the upgrade')).toBeInTheDocument()
    expect(screen.getByText(/Operation path is missing/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('VersionActivationDialog — content & zero-exposed warning', () => {
  const ZERO_EXPOSED_VERSION: ApiIntegrationVersionSummary = {
    ...V3_SAVED,
    exposed_count: 0,
    catalogue_count: 3,
  }

  function renderDialog() {
    const onClose = vi.fn()
    const onActivated = vi.fn()
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    const utils = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <VersionActivationDialog
            open
            integrationId="int-1"
            integrationName="Zendesk Support"
            version={ZERO_EXPOSED_VERSION}
            origin="upgrade"
            onClose={onClose}
            onActivated={onActivated}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return { ...utils, onClose, onActivated }
  }

  it('shows version/status/exposed counts, creator, zero-exposed warning and preserved bindings/sessions note', async () => {
    renderDialog()

    const dialog = await screen.findByRole('dialog', { name: /Activate version 3\?/ })
    expect(within(dialog).getByText('Zendesk Support')).toBeInTheDocument()
    expect(within(dialog).getByText('Draft')).toBeInTheDocument()
    expect(within(dialog).getByText('0 exposed / 3')).toBeInTheDocument()
    expect(within(dialog).getByText('User Carol')).toBeInTheDocument()
    expect(
      within(dialog).getByText(
        'This version has no exposed operations. Activating it will expose no tools.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'About activation' }))
    expect(
      await screen.findByText(
        'Activating makes this version’s exposed operations live for skills and agents. Existing skill bindings and permission grants are preserved; sessions are shared and unchanged.',
      ),
    ).toBeInTheDocument()
    closeHelpPopover()
    expect(within(dialog).getByText('Not now')).toBeInTheDocument()
    expect(within(dialog).getByText('Activate')).toBeInTheDocument()
  })

  it('closes without activating on "Not now" and invokes activation on "Activate"', async () => {
    activateImpl = async (versionId: string) => ({
      data: {
        integration_id: 'int-1',
        active_version_id: versionId,
        active_version_number: 3,
        activated_version: { ...ZERO_EXPOSED_VERSION, status: 'active' },
        integration_status: 'active',
      },
    })
    const { onClose, onActivated } = renderDialog()
    const dialog = await screen.findByRole('dialog', { name: /Activate version 3\?/ })

    fireEvent.click(buttonWithText(dialog, 'Not now'))
    expect(onClose).toHaveBeenCalled()
    expect(
      postCalls.filter((call) => call.url.endsWith('/activate')),
    ).toHaveLength(0)

    fireEvent.click(buttonWithText(dialog, 'Activate'))
    await waitFor(() => expect(onActivated).toHaveBeenCalled())
    expect(
      postCalls.some((call) => call.url === '/api-integrations/int-1/versions/v3/activate'),
    ).toBe(true)
  })
})

describe('ApiSpecUpgradePage — help dialog', () => {
  it('opens help with versioning/rollback/bindings explanations and closes again', async () => {
    renderPage()
    await waitForSource()

    fireEvent.click(screen.getByRole('button', { name: 'How versions work' }))
    expect(await screen.findByText('Versions are snapshots.')).toBeInTheDocument()
    expect(screen.getByText('Curation is in place.')).toBeInTheDocument()
    expect(
      screen.getByText('Upgrades create a version only when something changed.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Activation is the cutover.')).toBeInTheDocument()
    expect(screen.getByText('One active version at a time.')).toBeInTheDocument()
    expect(screen.getByText('Rollback')).toBeInTheDocument()
    expect(screen.getByText('Sessions are shared.')).toBeInTheDocument()
    expect(screen.getByText('Bindings and grants are preserved.')).toBeInTheDocument()
    expect(screen.getByText('“Changed” means')).toBeInTheDocument()

    const helpDialog = screen
      .getByText('Versions are snapshots.')
      .closest('.MuiDialog-root') as HTMLElement
    const closeButtons = within(helpDialog).getAllByRole('button', { name: 'Close' })
    fireEvent.click(closeButtons[closeButtons.length - 1])
    await waitFor(() => expect(screen.queryByText('Versions are snapshots.')).toBeNull())
  })
})

describe('ApiSpecUpgradePage — source URL and identical-spec no change', () => {
  it('prefills the saved source URL and loads the specification from it', async () => {
    renderPage()
    await waitForSource()

    const urlField = screen.getByLabelText('Specification URL') as HTMLInputElement
    expect(urlField.value).toBe('https://specs.example.test/petstore.json')
    fireEvent.click(screen.getByRole('button', { name: 'About upgrading a specification' }))
    expect(
      await screen.findByText(
        /Saved with version 2.*Use Load from URL to retrieve the latest specification/,
      ),
    ).toBeInTheDocument()
    closeHelpPopover()

    fireEvent.click(screen.getByRole('button', { name: 'Load from URL' }))
    await waitFor(() => {
      expect(
        (screen.getByLabelText('OpenAPI specification') as HTMLTextAreaElement).value,
      ).toBe(VALID_SPEC)
    })
    expect(postCalls.some((call) => call.url === '/api-integrations/spec-fetch')).toBe(true)
  })

  it('keeps the user on the source step with no version-2 operations UI when the spec is unchanged', async () => {
    compareImpl = async () => ({
      data: {
        ...COMPARE_RESULT,
        changed_operations: [],
        counts: { added: 0, removed: 0, modified: 0, unchanged: 3 },
      },
    })
    renderPage()
    await waitForSource()

    fireEvent.change(screen.getByLabelText('OpenAPI specification'), {
      target: { value: VALID_SPEC },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Compare & continue' }))

    expect(
      await screen.findByText('No changes — no new version was created'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Changed operations')).toBeNull()
    expect(screen.queryByText('Operations for version 3')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save Upgrade' })).toBeNull()
    // Still on the source step with the spec input available.
    expect(screen.getByLabelText('OpenAPI specification')).toBeInTheDocument()
    // Only compare ran; no save/version creation request was made.
    expect(postCalls).toHaveLength(1)
    expect(postCalls[0].url).toBe('/api-integrations/int-1/versions/compare')
  })
})
