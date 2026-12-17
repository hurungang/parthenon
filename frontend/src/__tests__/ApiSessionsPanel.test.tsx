/**
 * API Integrations sessions manager — S72, S73, S114.
 *
 * Covers the API auth subset (no oauth2/passthrough), default/active/configured
 * indicators without ever rendering a credential value, omission-preserves,
 * rotation updating the same session, delete/default handling, shared-across-
 * versions note and the standard dialog permission error pattern.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('react-i18next', async () => {
  const { tTest } = await import('./_i18nTestHelper')
  return { useTranslation: () => ({ t: tTest }) }
})

vi.mock('../hooks/useApiIntegrations', () => ({
  useApiIntegrationSessions: vi.fn(),
  useCreateApiSession: vi.fn(),
  useUpdateApiSession: vi.fn(),
  useDeleteApiSession: vi.fn(),
}))

import {
  useApiIntegrationSessions,
  useCreateApiSession,
  useDeleteApiSession,
  useUpdateApiSession,
} from '../hooks/useApiIntegrations'
import { ApiSessionsPanel } from '../pages/api-integrations/ApiSessionsPanel'
import type { ApiSession } from '../types'

function makeSession(overrides: Partial<ApiSession> & { id: string; name: string }): ApiSession {
  return {
    auth_type: 'api_key',
    is_active: true,
    is_default: false,
    credential_config: { in: 'header', name: 'X-API-Key' },
    credentials_configured: true,
    ...overrides,
  }
}

const SESSION_DEFAULT = makeSession({
  id: 's-1',
  name: 'Production',
  description: 'Live workspace',
  auth_type: 'api_key',
  is_default: true,
  is_active: true,
  credentials_configured: true,
  // Guard: any credential value present on the wire must never be rendered.
  ...({ credentials: { api_key: 'TOP-SECRET-VALUE' } } as Record<string, unknown>),
})

const SESSION_BEARER = makeSession({
  id: 's-2',
  name: 'Sandbox',
  description: 'Test workspace',
  auth_type: 'bearer_token',
  is_default: false,
  is_active: false,
  credentials_configured: false,
  credential_config: null,
})

let createMutate: ReturnType<typeof vi.fn>
let updateMutate: ReturnType<typeof vi.fn>
let deleteMutate: ReturnType<typeof vi.fn>

function setup(sessions: ApiSession[]) {
  createMutate = vi.fn().mockResolvedValue(makeSession({ id: 's-new', name: 'New' }))
  updateMutate = vi.fn().mockResolvedValue(makeSession({ id: 's-1', name: 'Production' }))
  deleteMutate = vi.fn().mockResolvedValue(undefined)

  vi.mocked(useApiIntegrationSessions).mockReturnValue({
    data: sessions,
    isLoading: false,
    error: null,
  } as any)
  vi.mocked(useCreateApiSession).mockReturnValue({
    mutateAsync: createMutate,
    isPending: false,
  } as any)
  vi.mocked(useUpdateApiSession).mockReturnValue({
    mutateAsync: updateMutate,
    isPending: false,
  } as any)
  vi.mocked(useDeleteApiSession).mockReturnValue({
    mutateAsync: deleteMutate,
    isPending: false,
  } as any)
}

function renderPanel(sessions: ApiSession[], onChanged?: () => void) {
  setup(sessions)
  return render(
    <MemoryRouter>
      <ApiSessionsPanel
        integrationId="int-1"
        integrationName="Zendesk Support"
        integrationSlug="zendesk"
        onChanged={onChanged}
      />
    </MemoryRouter>,
  )
}


async function chooseApiKeyPreset(dialog: HTMLElement, optionName: string) {
  const comboboxes = within(dialog).getAllByRole('combobox')
  fireEvent.mouseDown(comboboxes[1])
  fireEvent.click(await screen.findByRole('option', { name: optionName }))
}

beforeEach(() => {
  vi.clearAllMocks()
})

function closeHelpPopover() {
  const dialogs = screen.queryAllByRole('dialog')
  if (dialogs.length > 0) {
    fireEvent.keyDown(dialogs[dialogs.length - 1], { key: 'Escape' })
  }
}

describe('ApiSessionsPanel — list & indicators', () => {
  it('renders sessions with default / active / configured indicators and never renders secrets', () => {
    renderPanel([SESSION_DEFAULT, SESSION_BEARER])

    expect(screen.getByText('Production')).toBeInTheDocument()
    expect(screen.getByText('Sandbox')).toBeInTheDocument()
    expect(screen.getByText('Live workspace')).toBeInTheDocument()
    expect(screen.getAllByText('Default').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('API key')).toBeInTheDocument()
    expect(screen.getByText('Bearer token')).toBeInTheDocument()
    expect(screen.getByText('Configured')).toBeInTheDocument()
    expect(screen.getByText('Not configured')).toBeInTheDocument()
    expect(screen.getByText('Header:')).toBeInTheDocument()
    expect(screen.getByText('2 session(s) configured')).toBeInTheDocument()

    // Cross-version note lives behind the sessions help icon.
    fireEvent.click(screen.getByRole('button', { name: 'About sessions' }))
    expect(
      screen.getByText(
        'Sessions belong to the integration and are shared across all versions. Switching versions never changes sessions or credentials.',
      ),
    ).toBeInTheDocument()

    // No credential value is ever rendered.
    expect(screen.queryByText(/TOP-SECRET-VALUE/)).toBeNull()
    expect(document.body.textContent).not.toContain('TOP-SECRET-VALUE')
  })

  it('renders the empty state and the sole-session auto-default hint', () => {
    const { unmount } = renderPanel([])
    expect(screen.getByText('No sessions yet.')).toBeInTheDocument()
    expect(screen.getByText('0 session(s) configured')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About sessions' }))
    expect(
      screen.getByText('Add a session so agents can authenticate to this API.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'The only session is treated as the default session. Add another session to choose a different default.',
      ),
    ).toBeInTheDocument()
    unmount()

    renderPanel([SESSION_DEFAULT])
    fireEvent.click(screen.getByRole('button', { name: 'About sessions' }))
    expect(
      screen.getByText(
        'The only session is treated as the default session. Add another session to choose a different default.',
      ),
    ).toBeInTheDocument()
  })
})

describe('ApiSessionsPanel — create dialog', () => {
  it('offers only the API auth subset (no oauth2 / passthrough)', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    const combobox = within(dialog).getAllByRole('combobox')[0]
    fireEvent.mouseDown(combobox)

    const options = await screen.findAllByRole('option')
    const labels = options.map((option) => option.textContent)
    expect(labels).toEqual(
      expect.arrayContaining(['API key', 'Bearer token', 'Basic auth', 'No authentication']),
    )
    expect(labels).toHaveLength(4)
    expect(labels.some((label) => /oauth|passthrough/i.test(label ?? ''))).toBe(false)
  })

  it('defaults to bearer token (most common auth) and exposes authentication help', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    expect(within(dialog).getAllByRole('combobox')[0]).toHaveTextContent('Bearer token')
    const helpButton = within(dialog).getByRole('button', {
      name: 'About authentication methods',
    })
    fireEvent.click(helpButton)
    expect(
      screen.getByText('Which authentication method should I use?'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Bearer token — the most common method for modern REST APIs/),
    ).toBeInTheDocument()
    expect(screen.getByText(/X-API-Key header/)).toBeInTheDocument()
  })

  it('creates an api-key session (sole session forced default) with carrier metadata and credentials', async () => {
    const onChanged = vi.fn()
    renderPanel([], onChanged)
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Production' },
    })
    // Default is bearer token; switch to API key explicitly.
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'API key' }))
    await chooseApiKeyPreset(dialog, 'X-API-Key header')
    fireEvent.change(within(dialog).getByLabelText(/^API key/), {
      target: { value: 'key-123' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    const call = createMutate.mock.calls[0][0]
    expect(call.integrationId).toBe('int-1')
    expect(call.payload).toMatchObject({
      name: 'Production',
      auth_type: 'api_key',
      is_active: true,
      is_default: true,
      credential_config: { in: 'header', name: 'X-API-Key' },
      credentials: { api_key: 'key-123' },
    })
    expect(onChanged).toHaveBeenCalled()
  })

  it('defaults an api-key session to the Authorization: Bearer preset', async () => {
    const onChanged = vi.fn()
    renderPanel([], onChanged)
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Resend' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'API key' }))
    // Default preset is Authorization: Bearer <key>; explanation lives in the help popover.
    fireEvent.click(within(dialog).getByRole('button', { name: 'About API key delivery' }))
    expect(screen.getByText(/Sends Authorization: Bearer <key>/)).toBeInTheDocument()
    closeHelpPopover()
    fireEvent.change(within(dialog).getByLabelText(/^API key/), {
      target: { value: 're_12345' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    const call = createMutate.mock.calls[0][0]
    expect(call.payload).toMatchObject({
      name: 'Resend',
      auth_type: 'api_key',
      credential_config: { in: 'header', name: 'Authorization', as_bearer: true },
      credentials: { api_key: 're_12345' },
    })
  })

  it('supports custom header key and value with the Advanced preset', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Custom API' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'API key' }))
    await chooseApiKeyPreset(dialog, 'Advanced — custom header key and value')
    fireEvent.change(within(dialog).getByLabelText('Header name'), {
      target: { value: 'X-Custom-Auth' },
    })
    fireEvent.change(within(dialog).getByLabelText('Header value'), {
      target: { value: 'Token {api_key}' },
    })
    fireEvent.change(within(dialog).getByLabelText(/^API key/), {
      target: { value: 'custom-secret' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    const call = createMutate.mock.calls[0][0]
    expect(call.payload).toMatchObject({
      name: 'Custom API',
      auth_type: 'api_key',
      credential_config: {
        in: 'header',
        name: 'X-Custom-Auth',
        value_template: 'Token {api_key}',
      },
      credentials: { api_key: 'custom-secret' },
    })
  })

  it('rejects an Advanced header value without the {api_key} placeholder', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Bad custom API' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'API key' }))
    await chooseApiKeyPreset(dialog, 'Advanced — custom header key and value')
    fireEvent.change(within(dialog).getByLabelText('Header value'), {
      target: { value: 'Bearer static-literal' },
    })
    fireEvent.change(within(dialog).getByLabelText(/^API key/), {
      target: { value: 'custom-secret' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    expect(
      await within(dialog).findByText(
        'Header value must include {api_key} where the stored API key is inserted.',
      ),
    ).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('supports the Query parameter preset with a custom parameter name', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Query API' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'API key' }))
    await chooseApiKeyPreset(dialog, 'Query parameter')
    fireEvent.change(within(dialog).getByLabelText('Query parameter name'), {
      target: { value: 'token' },
    })
    fireEvent.change(within(dialog).getByLabelText(/^API key/), {
      target: { value: 'query-secret' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    const call = createMutate.mock.calls[0][0]
    expect(call.payload).toMatchObject({
      name: 'Query API',
      auth_type: 'api_key',
      credential_config: { in: 'query', name: 'token' },
      credentials: { api_key: 'query-secret' },
    })
  })

  it('creates a bearer-token session and requires the token', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Bearer session' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'Bearer token' }))

    // Missing token -> validation error in the dialog, no API call.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))
    expect(
      await within(dialog).findByText('Enter the credentials for this session, or choose "No authentication".'),
    ).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()

    fireEvent.change(within(dialog).getByLabelText(/Bearer token/), {
      target: { value: 'tok-secret' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    expect(createMutate.mock.calls[0][0].payload).toMatchObject({
      name: 'Bearer session',
      auth_type: 'bearer_token',
      credentials: { token: 'tok-secret' },
    })
  })

  it('creates a basic-auth session requiring both username and password', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Basic session' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'Basic auth' }))
    fireEvent.change(within(dialog).getByLabelText(/Username/), { target: { value: 'alice' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))
    expect(
      await within(dialog).findByText('Enter the credentials for this session, or choose "No authentication".'),
    ).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()

    fireEvent.change(within(dialog).getByLabelText(/Password/), { target: { value: 'pw' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))
    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    expect(createMutate.mock.calls[0][0].payload).toMatchObject({
      auth_type: 'basic_auth',
      credentials: { username: 'alice', password: 'pw' },
    })
  })

  it('creates a no-auth session without sending credentials', async () => {
    renderPanel([])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Public API' },
    })
    fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0])
    fireEvent.click(await screen.findByRole('option', { name: 'No authentication' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'About session credentials' }))
    expect(
      screen.getByText('No authentication — requests are sent without credentials.'),
    ).toBeInTheDocument()
    closeHelpPopover()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() => expect(createMutate).toHaveBeenCalledTimes(1))
    const payload = createMutate.mock.calls[0][0].payload
    expect(payload.auth_type).toBe('none')
    expect(payload).not.toHaveProperty('credentials')
  })

  it('rejects duplicate session names and blank names in the dialog', async () => {
    renderPanel([SESSION_DEFAULT])
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    let dialog = await screen.findByRole('dialog')

    // Blank name
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))
    expect(await within(dialog).findByText('Session name is required.')).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()

    // Duplicate name (case-insensitive)
    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'production' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))
    expect(
      await within(dialog).findByText(
        'A session named "production" already exists for this integration.',
      ),
    ).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('shows a 403 permission error first in the dialog content and clears it on reopen', async () => {
    renderPanel([])
    createMutate.mockRejectedValueOnce({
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
    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    let dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText(/Session name/), {
      target: { value: 'Production' },
    })
    fireEvent.change(within(dialog).getByLabelText(/Bearer token/), {
      target: { value: 'token-123' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Session' }))

    await waitFor(() =>
      expect(within(dialog).getByText('Permission Denied:')).toBeInTheDocument(),
    )
    const content = dialog.querySelector('.MuiDialogContent-root') as HTMLElement
    expect(content.firstElementChild?.textContent).toContain('Permission Denied:')
    expect(within(dialog).getByText(/integration::api_integration/)).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: 'Add Session' }))
    dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByText('Permission Denied:')).toBeNull()
  })
})

describe('ApiSessionsPanel — edit, default, active, delete', () => {
  it('edits a session while a blank secret preserves the stored credential', async () => {
    renderPanel([SESSION_DEFAULT, SESSION_BEARER])
    const row = screen.getByText('Production').closest('tr')!
    const buttons = within(row).getAllByRole('button')
    fireEvent.click(buttons[0]) // edit

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Edit Session')).toBeInTheDocument()
    const nameInput = within(dialog).getByLabelText(/Session name/) as HTMLInputElement
    expect(nameInput.value).toBe('Production')
    // Stored secret is never displayed; the placeholder tells the admin to leave blank to keep.
    const secretInput = within(dialog).getByLabelText(/^API key/) as HTMLInputElement
    expect(secretInput.value).toBe('')
    expect(secretInput.placeholder).toContain('stored — leave blank to keep')
    expect(within(dialog).getByText('stored')).toBeInTheDocument()

    fireEvent.change(within(dialog).getByLabelText('Description'), {
      target: { value: 'Updated description' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save Session' }))

    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1))
    const call = updateMutate.mock.calls[0][0]
    expect(call.integrationId).toBe('int-1')
    expect(call.sessionId).toBe('s-1')
    expect(call.payload.description).toBe('Updated description')
    expect(call.payload).not.toHaveProperty('credentials')
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('rotates a secret on the same session row without duplicating it', async () => {
    renderPanel([SESSION_DEFAULT])
    const row = screen.getByText('Production').closest('tr')!
    fireEvent.click(within(row).getAllByRole('button')[0])

    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText(/^API key/), {
      target: { value: 'rotated-key' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save Session' }))

    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1))
    const call = updateMutate.mock.calls[0][0]
    expect(call.sessionId).toBe('s-1')
    expect(call.payload.credentials).toEqual({ api_key: 'rotated-key' })
    expect(call.payload.credential_config).toEqual({ in: 'header', name: 'X-API-Key' })
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('sets another session as default via the radio control', async () => {
    const onChanged = vi.fn()
    renderPanel([SESSION_DEFAULT, SESSION_BEARER], onChanged)

    const defaultRow = screen.getByText('Production').closest('tr')!
    expect(within(defaultRow).getByRole('radio')).toBeChecked()

    const otherRow = screen.getByText('Sandbox').closest('tr')!
    const otherRadio = within(otherRow).getByRole('radio')
    expect(otherRadio).not.toBeChecked()
    fireEvent.click(otherRadio)

    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1))
    expect(updateMutate.mock.calls[0][0]).toEqual({
      integrationId: 'int-1',
      sessionId: 's-2',
      payload: { is_default: true },
    })
    expect(onChanged).toHaveBeenCalled()
  })

  it('toggles session active state', async () => {
    renderPanel([SESSION_DEFAULT, SESSION_BEARER])
    const row = screen.getByText('Production').closest('tr')!
    const toggle = within(row).getByRole('checkbox')
    expect(toggle).toBeChecked()
    fireEvent.click(toggle)

    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1))
    expect(updateMutate.mock.calls[0][0]).toEqual({
      integrationId: 'int-1',
      sessionId: 's-1',
      payload: { is_active: false },
    })
  })

  it('keeps the default session delete blocked while other sessions exist, and deletes the default when it is the only one', async () => {
    const onChanged = vi.fn()
    const { unmount } = renderPanel([SESSION_DEFAULT, SESSION_BEARER], onChanged)

    const defaultRow = screen.getByText('Production').closest('tr')!
    const defaultButtons = within(defaultRow).getAllByRole('button')
    // Edit + delete; delete is the last icon button and must be disabled for a default with siblings.
    expect(defaultButtons[defaultButtons.length - 1]).toBeDisabled()

    const otherRow = screen.getByText('Sandbox').closest('tr')!
    const otherButtons = within(otherRow).getAllByRole('button')
    expect(otherButtons[otherButtons.length - 1]).not.toBeDisabled()
    fireEvent.click(otherButtons[otherButtons.length - 1])

    await waitFor(() => expect(deleteMutate).toHaveBeenCalledTimes(1))
    expect(deleteMutate.mock.calls[0][0]).toEqual({ integrationId: 'int-1', sessionId: 's-2' })
    expect(onChanged).toHaveBeenCalled()
    unmount()

    // Sole session is treated as default and CAN be deleted.
    vi.clearAllMocks()
    renderPanel([SESSION_DEFAULT], onChanged)
    const soleRow = screen.getByText('Production').closest('tr')!
    const soleButtons = within(soleRow).getAllByRole('button')
    expect(soleButtons[soleButtons.length - 1]).not.toBeDisabled()
    fireEvent.click(soleButtons[soleButtons.length - 1])
    await waitFor(() => expect(deleteMutate).toHaveBeenCalledTimes(1))
  })

  it('shows a delete permission error and keeps the session in the list', async () => {
    renderPanel([SESSION_DEFAULT, SESSION_BEARER])
    deleteMutate.mockRejectedValueOnce({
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
    const otherRow = screen.getByText('Sandbox').closest('tr')!
    const buttons = within(otherRow).getAllByRole('button')
    fireEvent.click(buttons[buttons.length - 1])

    await waitFor(() => expect(screen.getByText('Permission Denied:')).toBeInTheDocument())
    expect(screen.getByText('Sandbox')).toBeInTheDocument()
  })
})
