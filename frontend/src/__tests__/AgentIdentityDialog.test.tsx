import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, act, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const mockGet = vi.fn()

vi.mock('../api/apiClient', () => ({
  default: {
    get: mockGet,
    post: vi.fn().mockResolvedValue({ data: {} }),
    put: vi.fn().mockResolvedValue({ data: {} }),
    delete: vi.fn().mockResolvedValue({ data: {} }),
  },
}))

const onClose = vi.fn()
const onSaved = vi.fn().mockResolvedValue(undefined)

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

describe('AgentIdentityDialog', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  // ── OAuth-only creation mode ────────────────────────────────────────────────

  it('renders create dialog title', async () => {
    const { AgentIdentityDialog } = await import('../components/agents/AgentIdentityDialog')
    render(<AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.createTitle')).toBeDefined()
    })
  })

  it('renders OAuth instructions and Sign In as Agent button', async () => {
    const { AgentIdentityDialog } = await import('../components/agents/AgentIdentityDialog')
    render(<AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.oauthInstructions')).toBeDefined()
      expect(screen.getByText('agents.identities.signInAsAgent')).toBeDefined()
    })
  })

  it('renders OAuth note about bootstrap config', async () => {
    const { AgentIdentityDialog } = await import('../components/agents/AgentIdentityDialog')
    render(<AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.oauthNote')).toBeDefined()
    })
  })

  it('calls GET authorize endpoint when Sign In as Agent button is clicked', async () => {
    const authUrl = 'http://keycloak/realms/ai_agents/auth?...'
    mockGet.mockResolvedValueOnce({ data: { authorization_url: authUrl } })

    const mockOpen = vi.fn()
    vi.stubGlobal('open', mockOpen)

    const { AgentIdentityDialog } = await import('../components/agents/AgentIdentityDialog')
    render(<AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />, { wrapper })

    await waitFor(() => {
      expect(screen.getByText('agents.identities.signInAsAgent')).toBeDefined()
    })

    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.signInAsAgent'))
    })

    await waitFor(() => {
      expect(mockGet).toHaveBeenCalledWith('/agents/identities/oauth/authorize')
      expect(mockOpen).toHaveBeenCalledWith(
        authUrl,
        'agentOAuth',
        'width=600,height=700,menubar=no,toolbar=no,location=yes,status=no',
      )
    })

    vi.unstubAllGlobals()
  })

  it('calls onSaved and onClose when OAuth success message is received', async () => {
    const authUrl = 'http://keycloak/realms/ai_agents/auth?...'
    mockGet.mockResolvedValueOnce({ data: { authorization_url: authUrl } })

    const mockPopup = { closed: false, close: vi.fn() }
    const mockOpen = vi.fn(() => mockPopup)
    vi.stubGlobal('open', mockOpen)

    const { AgentIdentityDialog } = await import('../components/agents/AgentIdentityDialog')
    render(<AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />, { wrapper })

    await waitFor(() => {
      expect(screen.getByText('agents.identities.signInAsAgent')).toBeDefined()
    })

    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.signInAsAgent'))
    })

    // Simulate successful OAuth callback
    await act(async () => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: {
            type: 'AGENT_OAUTH_SUCCESS',
            identity: { id: 'new-id', name: 'agent@ai_agents' },
          },
        }),
      )
    })

    await waitFor(() => {
      expect(onSaved).toHaveBeenCalled()
      expect(onClose).toHaveBeenCalled()
    })

    vi.unstubAllGlobals()
  })

  it('shows error when OAuth error message is received', async () => {
    const authUrl = 'http://keycloak/realms/ai_agents/auth?...'
    mockGet.mockResolvedValueOnce({ data: { authorization_url: authUrl } })

    const mockPopup = { closed: false, close: vi.fn() }
    const mockOpen = vi.fn(() => mockPopup)
    vi.stubGlobal('open', mockOpen)

    const { AgentIdentityDialog } = await import('../components/agents/AgentIdentityDialog')
    render(<AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />, { wrapper })

    await waitFor(() => {
      expect(screen.getByText('agents.identities.signInAsAgent')).toBeDefined()
    })

    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.signInAsAgent'))
    })

    // Simulate OAuth error
    await act(async () => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: {
            type: 'AGENT_OAUTH_ERROR',
            error: 'access_denied',
            errorDescription: 'User cancelled',
          },
        }),
      )
    })

    await waitFor(() => {
      // PermissionDeniedAlert will be shown
      expect(screen.getByText(/User cancelled/)).toBeDefined()
    })

    vi.unstubAllGlobals()
  })
})

// ── Built-in identity creation mode (builtin-agent-identities) ────────────────
//
// The built-in branch adds the evaluation statement, the can/cannot lists, the
// provider-benefits pitch with a route to provider config, inline name
// validation, the pre-emptive quota panel and the structured 403 quota alert.
// The page drives the list/usage reads from `agentIdentityApi` / `tenantApi`,
// so those helpers are mocked (not the raw apiClient) here.

vi.mock('../api/agentIdentityApi', async () => {
  const actual = await vi.importActual<typeof import('../api/agentIdentityApi')>(
    '../api/agentIdentityApi',
  )
  return {
    ...actual,
    listAgentIdentities: vi.fn().mockResolvedValue([]),
    createBuiltInIdentity: vi.fn(),
  }
})

vi.mock('../api/tenantApi', async () => {
  const actual = await vi.importActual<typeof import('../api/tenantApi')>(
    '../api/tenantApi',
  )
  return {
    ...actual,
    getTenantUsage: vi.fn(),
  }
})

describe('AgentIdentityDialog — built-in identity mode', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  async function openBuiltInMode() {
    const dialog = await import('../components/agents/AgentIdentityDialog')
    const identityApi = await import('../api/agentIdentityApi')
    const tenantApi = await import('../api/tenantApi')
    vi.mocked(identityApi.listAgentIdentities).mockResolvedValue([])
    vi.mocked(tenantApi.getTenantUsage).mockResolvedValue({
      tier: 'free',
      max_users: 10,
      max_agent_types: 5,
      monthly_agent_executions: 100,
      max_builtin_agent_identities: 5,
      users: 1,
      agent_types: 0,
      executions_this_month: 0,
      builtin_agent_identities: 1,
    })
    render(
      <dialog.AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    // Switch to the built-in option (the option card is clickable via its radio label).
    await waitFor(() => {
      expect(
        screen.getByText('agents.identities.createBuiltInOptionTitle'),
      ).toBeDefined()
    })
    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.createBuiltInOptionTitle'))
    })
    return { identityApi, tenantApi }
  }

  it('both create-kind options are visible before any selection', async () => {
    await openBuiltInMode()
    expect(
      screen.getByText('agents.identities.createKindQuestion'),
    ).toBeDefined()
    expect(screen.getByText('agents.identities.createProviderOptionTitle')).toBeDefined()
    expect(screen.getByText('agents.identities.createBuiltInOptionTitle')).toBeDefined()
  })

  it('shows a compact limitations bar that opens a details dialog', async () => {
    await openBuiltInMode()
    await waitFor(() => {
      expect(screen.getByText('agents.identities.builtInLimitationsTitle')).toBeDefined()
    })

    // Quiet by default: no can/cannot lists and no provider pitch.
    expect(screen.queryByText('agents.identities.builtInCanTitle')).toBeNull()
    expect(screen.queryByText('agents.identities.providerPitchTitle')).toBeNull()

    await act(async () => {
      fireEvent.click(screen.getByTestId('built-in-limitations-help'))
    })
    await waitFor(() => {
      expect(
        screen.getByText('agents.identities.builtInLimitationsDialogTitle'),
      ).toBeDefined()
      expect(
        screen.getByText('agents.identities.limitationsBuiltInNoCredentials'),
      ).toBeDefined()
      expect(
        screen.getByText('agents.identities.limitationsProviderExternalAuth'),
      ).toBeDefined()
    })
  })

  it('creates a built-in identity with the typed name and closes', async () => {
    const { identityApi } = await openBuiltInMode()
    vi.mocked(identityApi.createBuiltInIdentity).mockResolvedValue({
      id: 'new-builtin',
      name: 'eval-agent',
      identity_kind: 'built_in',
      identity_type: 'realm_user',
      realm_name: null,
      realm_username: null,
      status: 'active',
      token_expires_at: null,
      has_refresh_token: false,
      refresh_token_expires_at: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })

    const nameField = screen.getByLabelText(/agents\.identities\.nameLabel/)
    await act(async () => {
      fireEvent.change(nameField, { target: { value: 'eval-agent' } })
    })

    const submit = screen.getByText('agents.identities.createBuiltInSubmit')
    await act(async () => {
      fireEvent.click(submit)
    })

    await waitFor(() => {
      expect(identityApi.createBuiltInIdentity).toHaveBeenCalledWith({
        name: 'eval-agent',
        identity_kind: 'built_in',
      })
      expect(onSaved).toHaveBeenCalled()
      expect(onClose).toHaveBeenCalled()
    })
  })

  it('rejects an invalid name inline (empty / charset)', async () => {
    await openBuiltInMode()
    const nameField = screen.getByLabelText(/agents\.identities\.nameLabel/)
    // Blur on empty triggers the required-field message.
    await act(async () => {
      fireEvent.blur(nameField)
    })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.nameRequired')).toBeDefined()
    })
    // The submit button is disabled while invalid.
    const submit = screen.getByText('agents.identities.createBuiltInSubmit').closest('button')
    expect(submit?.disabled).toBe(true)
  })

  it('renders the pre-emptive quota panel when the limit is reached', async () => {
    const dialog = await import('../components/agents/AgentIdentityDialog')
    const identityApi = await import('../api/agentIdentityApi')
    const tenantApi = await import('../api/tenantApi')
    vi.mocked(identityApi.listAgentIdentities).mockResolvedValue([])
    vi.mocked(tenantApi.getTenantUsage).mockResolvedValue({
      tier: 'free',
      max_users: 10,
      max_agent_types: 5,
      monthly_agent_executions: 100,
      max_builtin_agent_identities: 5,
      users: 1,
      agent_types: 0,
      executions_this_month: 0,
      builtin_agent_identities: 5, // at the limit
    })
    render(
      <dialog.AgentIdentityDialog open={true} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      expect(
        screen.getByText('agents.identities.createBuiltInOptionTitle'),
      ).toBeDefined()
    })
    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.createBuiltInOptionTitle'))
    })
    await waitFor(() => {
      expect(screen.getByTestId('identity-quota-panel')).toBeDefined()
    })
    // The name field is not offered at the limit.
    expect(screen.queryByLabelText(/agents\.identities\.nameLabel/)).toBeNull()
  })

  it('renders the structured quota 403 alert inside the dialog on refusal', async () => {
    const { identityApi } = await openBuiltInMode()
    // A race: usage read said there was room, but the server refuses at create.
    vi.mocked(identityApi.createBuiltInIdentity).mockRejectedValue(
      Object.assign(new Error('quota'), {
        isAxiosError: true,
        response: {
          status: 403,
          data: {
            detail: {
              code: 'quota_exhausted',
              quota_type: 'builtin_agent_identities',
              tier: 'free',
              limit: 5,
              used: 5,
              upgrade_path:
                'Upgrade your plan or connect your own identity provider to raise this limit',
            },
          },
        },
      }),
    )

    const nameField = screen.getByLabelText(/agents\.identities\.nameLabel/)
    await act(async () => {
      fireEvent.change(nameField, { target: { value: 'eval-race' } })
    })
    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.createBuiltInSubmit'))
    })

    await waitFor(() => {
      const alert = screen.getByTestId('quota-blocked-alert')
      expect(alert.textContent).toContain('tenant.quota.blockedTitle')
      expect(alert.textContent).toContain('tenant.quota.blockedBody')
    })
    // The dialog stays open — no navigation or close on refusal.
    expect(onClose).not.toHaveBeenCalled()
  })
})
