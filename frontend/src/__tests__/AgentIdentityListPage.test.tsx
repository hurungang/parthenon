import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, act, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

// Identities using the new realm_user model (realm_name + realm_username + token fields)
const MOCK_IDENTITIES = [
  {
    id: 'id-1',
    name: 'OAuth Bot',
    realm_name: 'ai_agents',
    realm_username: 'agent-user-1',
    status: 'active',
    token_expires_at: '2099-01-01T00:00:00Z',  // active token
    has_refresh_token: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 'id-2',
    name: 'Suspended Bot',
    realm_name: 'ai_agents',
    realm_username: 'agent-user-2',
    status: 'suspended',
    token_expires_at: null,  // no token
    has_refresh_token: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
]

// Named mock reference — accessed directly in tests without a static import
// (static import of apiClient would cause vi.mock factory to evaluate before MOCK_IDENTITIES is defined)
const mockApiClient = {
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}

vi.mock('../api/apiClient', () => ({ default: mockApiClient }))

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

describe('AgentIdentityListPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApiClient.get.mockResolvedValue({ data: MOCK_IDENTITIES })
    mockApiClient.post.mockResolvedValue({ data: MOCK_IDENTITIES[0] })
    mockApiClient.put.mockResolvedValue({ data: MOCK_IDENTITIES[0] })
    mockApiClient.delete.mockResolvedValue({ data: {} })
  })

  it('renders the page heading', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.title')).toBeDefined()
    })
  })

  it('renders identity names from API data', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('OAuth Bot')).toBeDefined()
      expect(screen.getByText('Suspended Bot')).toBeDefined()
    })
  })

  it('renders realm_name column', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.realmName')).toBeDefined()
    })
  })

  it('renders realm_username column', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.realmUsername')).toBeDefined()
    })
  })

  it('renders realm values for each identity row', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      // Both identities share the same realm name
      const realmCells = screen.getAllByText('ai_agents')
      expect(realmCells.length).toBeGreaterThanOrEqual(2)
    })
  })

  it('renders status chips', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.statusActive')).toBeDefined()
      expect(screen.getByText('agents.identities.statusSuspended')).toBeDefined()
    })
  })

  it('renders token active chip when token_expires_at is in the future', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.tokenActive')).toBeDefined()
    })
  })

  it('renders no-token indicator when token_expires_at is null', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.noToken')).toBeDefined()
    })
  })

  // TODO: Column does not exist - actual columns are: name, realmName, realmUsername, status, tokenStatus, actions
  it.skip('renders OAuth section column header', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.oauthSection')).toBeDefined()
    })
  })

  it('renders Add Identity button', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.create')).toBeDefined()
    })
  })

  it('opens AgentIdentityDialog when Add Identity is clicked', async () => {
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })

    await waitFor(() => {
      expect(screen.getByText('agents.identities.create')).toBeDefined()
    })

    await act(async () => {
      fireEvent.click(screen.getByText('agents.identities.create'))
    })

    await waitFor(() => {
      expect(screen.getByText('agents.identities.createTitle')).toBeDefined()
    })
  })
})

describe('AgentIdentityListPage — conditional action buttons', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows green refresh button when refresh token is valid', async () => {
    const identityWithRefresh = {
      id: 'id-r1',
      name: 'Refresh Bot',
      realm_name: 'ai_agents',
      realm_username: 'agent-user-r',
      status: 'active',
      token_expires_at: '2099-01-01T00:00:00Z',
      has_refresh_token: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    mockApiClient.get.mockResolvedValueOnce({ data: [identityWithRefresh] })
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    const { container } = render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Refresh Bot'))
    // Green success-colored refresh button must exist
    expect(container.querySelector('.MuiIconButton-colorSuccess')).not.toBeNull()
  })

  it('shows red reauth button when refresh token is invalid', async () => {
    const identityNoRefresh = {
      id: 'id-nr1',
      name: 'NoRefresh Bot',
      realm_name: 'ai_agents',
      realm_username: 'agent-user-n',
      status: 'suspended',
      token_expires_at: null,
      has_refresh_token: false,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    mockApiClient.get.mockResolvedValueOnce({ data: [identityNoRefresh] })
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    const { container } = render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('NoRefresh Bot'))
    // No success-colored button — only the error-colored reauth and delete buttons
    expect(container.querySelector('.MuiIconButton-colorSuccess')).toBeNull()
  })

  it('refresh button calls refresh-token endpoint', async () => {
    const identityWithRefresh = {
      id: 'id-r2',
      name: 'Refresh Bot 2',
      realm_name: 'ai_agents',
      realm_username: 'agent-user-r2',
      status: 'active',
      token_expires_at: '2099-01-01T00:00:00Z',
      has_refresh_token: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    mockApiClient.get.mockResolvedValueOnce({ data: [identityWithRefresh] })
    mockApiClient.post.mockResolvedValueOnce({ data: {} })
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    const { container } = render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Refresh Bot 2'))
    const refreshBtn = container.querySelector('.MuiIconButton-colorSuccess') as HTMLElement
    await act(async () => { fireEvent.click(refreshBtn) })
    await waitFor(() => {
      expect(mockApiClient.post).toHaveBeenCalledWith('/agents/identities/id-r2/refresh-token')
    })
  })

  it('reauth button calls reauth-url endpoint and opens popup', async () => {
    const identityNoRefresh = {
      id: 'id-nr2',
      name: 'NoRefresh Bot 2',
      realm_name: 'ai_agents',
      realm_username: 'agent-user-n2',
      status: 'suspended',
      token_expires_at: null,
      has_refresh_token: false,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    // The page also reads tenant usage for the quota strip; answer by URL so
    // the reauth-url call is not consumed by the usage query.
    mockApiClient.get.mockImplementation((url: string) => {
      if (url === '/agents/identities') return Promise.resolve({ data: [identityNoRefresh] })
      if (url === '/tenant/usage') {
        return Promise.resolve({
          data: {
            tier: 'free',
            max_users: 10,
            max_agent_types: 5,
            monthly_agent_executions: 100,
            max_builtin_agent_identities: 5,
            users: 1,
            agent_types: 0,
            executions_this_month: 0,
            builtin_agent_identities: 0,
          },
        })
      }
      if (url.endsWith('/reauth-url')) {
        return Promise.resolve({ data: { authorization_url: 'https://auth.example.com/authorize' } })
      }
      return Promise.resolve({ data: [] })
    })
    const windowOpenSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('NoRefresh Bot 2'))
    // Buttons per row (with 1 identity): [Add Identity, assign, reauth, delete]
    const buttons = screen.getAllByRole('button')
    await act(async () => { fireEvent.click(buttons[2]) })
    await waitFor(() => {
      expect(mockApiClient.get).toHaveBeenCalledWith('/agents/identities/id-nr2/reauth-url')
      expect(windowOpenSpy).toHaveBeenCalledWith(
        'https://auth.example.com/authorize',
        expect.any(String),
        expect.any(String),
      )
    })
    windowOpenSpy.mockRestore()
  })
})

/**
 * FIX-20261116-061805 — token status must reflect the REFRESH token.
 *
 * Approved semantics (option 2A): when a refresh token exists the chip is
 * driven only by `refresh_token_expires_at`; an expired access token is not
 * an error while the credential can still be refreshed. Only when no refresh
 * token exists does the access-token expiry drive the status.
 */
describe('AgentIdentityListPage — token status reflects refresh token', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  const identityRow = (name: string): HTMLElement => {
    const row = screen.getByText(name).closest('tr')
    if (!row) throw new Error(`row for ${name} not found`)
    return row as HTMLElement
  }

  /** Chip labels only — avoids matching unrelated cell text (e.g. realm_username). */
  const chipLabels = (row: HTMLElement): string[] =>
    Array.from(row.querySelectorAll('.MuiChip-root')).map((chip) => chip.textContent ?? '')

  it('renders a NON-expired token status when access token expired but refresh token is valid', async () => {
    const refreshBackedIdentity = {
      id: 'id-refresh-valid',
      name: 'Refreshable Bot',
      realm_name: 'ai_agents',
      realm_username: 'agent-user-refresh-valid',
      status: 'active',
      // Access token already expired — but the refresh token is valid.
      token_expires_at: '2020-01-01T00:00:00Z',
      refresh_token_expires_at: '2099-01-01T00:00:00Z',
      has_refresh_token: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    mockApiClient.get.mockResolvedValueOnce({ data: [refreshBackedIdentity] })
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Refreshable Bot'))

    const row = identityRow('Refreshable Bot')
    const labels = chipLabels(row)
    expect(labels.some((label) => /expired/i.test(label))).toBe(false)
    expect(row.querySelector('.MuiChip-colorError')).toBeNull()
  })

  it('renders EXPIRED token status when refresh token expired even though access token is still valid', async () => {
    const unrefreshableIdentity = {
      id: 'id-refresh-expired',
      name: 'Unrefreshable Bot',
      realm_name: 'ai_agents',
      realm_username: 'agent-user-refresh-expired',
      status: 'active',
      // Access token still valid — but the refresh token is gone.
      token_expires_at: '2099-01-01T00:00:00Z',
      refresh_token_expires_at: '2020-01-01T00:00:00Z',
      has_refresh_token: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    mockApiClient.get.mockResolvedValueOnce({ data: [unrefreshableIdentity] })
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Unrefreshable Bot'))

    const row = identityRow('Unrefreshable Bot')
    const labels = chipLabels(row)
    expect(labels.some((label) => /expired/i.test(label))).toBe(true)
  })
})

// ── Built-in kind, quota strip and kind-aware actions (builtin-agent-identities) ─

describe('AgentIdentityListPage — built-in identity surfaces', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  const usage = {
    tier: 'free',
    max_users: 10,
    max_agent_types: 5,
    monthly_agent_executions: 100,
    max_builtin_agent_identities: 5,
    users: 1,
    agent_types: 0,
    executions_this_month: 0,
    builtin_agent_identities: 1,
  }

  const builtinIdentity = {
    id: 'id-builtin-1',
    name: 'Eval Agent',
    identity_kind: 'built_in',
    realm_name: null,
    realm_username: null,
    status: 'active',
    token_expires_at: null,
    has_refresh_token: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }

  const providerIdentity = {
    id: 'id-provider-1',
    name: 'OAuth Agent',
    identity_kind: 'provider_backed',
    realm_name: 'ai_agents',
    realm_username: 'oauth-agent',
    status: 'active',
    token_expires_at: '2099-01-01T00:00:00Z',
    has_refresh_token: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }

  function mockListAndUsage(identities: unknown[], usageOverride = usage) {
    mockApiClient.get.mockImplementation((url: string) => {
      if (url === '/agents/identities') return Promise.resolve({ data: identities })
      if (url === '/tenant/usage') return Promise.resolve({ data: usageOverride })
      return Promise.resolve({ data: [] })
    })
  }

  const rowFor = (name: string): HTMLElement => {
    const row = screen.getByText(name).closest('tr')
    if (!row) throw new Error(`row for ${name} not found`)
    return row as HTMLElement
  }

  it('shows the kind chip (Built-in vs provider) per row', async () => {
    mockListAndUsage([builtinIdentity, providerIdentity])
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Eval Agent'))

    const builtInRow = rowFor('Eval Agent')
    expect(builtInRow.textContent).toContain('agents.identities.kindBuiltIn')
    const providerRow = rowFor('OAuth Agent')
    expect(providerRow.textContent).toContain('agents.identities.kindProvider')
  })

  it('shows "not applicable" for a built-in row and no token chip', async () => {
    mockListAndUsage([builtinIdentity])
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Eval Agent'))

    const row = rowFor('Eval Agent')
    expect(row.textContent).toContain('agents.identities.tokenNotApplicable')
    // No token status chip (success/warning/error) on a built-in row.
    const tokenChips = Array.from(row.querySelectorAll('.MuiChip-root')).map(
      (c) => c.textContent ?? '',
    )
    expect(tokenChips.some((label) => /tokenActive|tokenExpired|tokenExpiringSoon/i.test(label))).toBe(
      false,
    )
  })

  it('renders the quota strip with used/limit from tenant usage', async () => {
    mockListAndUsage([builtinIdentity])
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.quotaTitle')).toBeDefined()
    })
    expect(screen.getByText('agents.identities.quotaCounter')).toBeDefined()
  })

  it('shows the "limit reached" caption when used equals limit', async () => {
    mockListAndUsage([builtinIdentity], { ...usage, builtin_agent_identities: 5 })
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText('agents.identities.quotaLimitReached')).toBeDefined()
    })
  })

  it('offers retire + assign-roles on a built-in row, refresh/re-auth on a provider row', async () => {
    mockListAndUsage([builtinIdentity, providerIdentity])
    const { AgentIdentityListPage } = await import('../pages/agents/AgentIdentityListPage')
    render(<AgentIdentityListPage />, { wrapper })
    await waitFor(() => screen.getByText('Eval Agent'))

    // Built-in row: retire icon button present, no success (refresh) button.
    const builtInRow = rowFor('Eval Agent')
    expect(builtInRow.querySelector('.MuiIconButton-colorWarning')).not.toBeNull()
    expect(builtInRow.querySelector('.MuiIconButton-colorSuccess')).toBeNull()

    // Provider row: success (refresh) button present, no warning (retire) button.
    const providerRow = rowFor('OAuth Agent')
    expect(providerRow.querySelector('.MuiIconButton-colorSuccess')).not.toBeNull()
    expect(providerRow.querySelector('.MuiIconButton-colorWarning')).toBeNull()
  })
})

