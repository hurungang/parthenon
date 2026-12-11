/**
 * LoginPage — workspace sign-in UI (change: workspace-signin-and-config-clarity).
 *
 * Covers the public `/<workspace>/login` route and its branding/recovery
 * states, the single-membership direct sign-in, the multi-membership chooser
 * with the short-lived selection credential exchange, the "forgot the
 * workspace?" path and the copyable sign-in link.
 *
 * The password is never expected to reach storage and the selection
 * credential is only exchanged (never used as a session token).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

// Interpolation-aware t: the workspace NAME must be assertable.
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, opts?: Record<string, unknown>) =>
      opts ? `${k} ${Object.values(opts).join(' / ')}` : k,
  }),
}))

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual =
    await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

const mockSetToken = vi.fn()
const mockLogin = vi.fn()
const mockBindTenantSlug = vi.fn()
const mockClearResolvedTenant = vi.fn()
const mockRefreshProviders = vi.fn()

vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({
    login: mockLogin,
    isAuthenticated: false,
    token: null,
    claims: null,
    logout: vi.fn(),
    setToken: mockSetToken,
    multiTenancyEnabled: true,
    resolvedTenant: null,
    refreshProviders: mockRefreshProviders,
    bindTenantSlug: mockBindTenantSlug,
    clearResolvedTenant: mockClearResolvedTenant,
  }),
}))

vi.mock('../api/systemConfigApi', () => ({
  getIdentityProviders: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  getSuperAdminStatus: vi.fn(() =>
    Promise.resolve({ is_enabled: false, username: null, last_login_at: null }),
  ),
  superAdminLogin: vi.fn(),
}))

vi.mock('../api/tenantAuthApi', async () => {
  const actual =
    await vi.importActual<typeof import('../api/tenantAuthApi')>(
      '../api/tenantAuthApi',
    )
  return {
    ...actual,
    discoverTenant: vi.fn(),
    loginPassword: vi.fn(),
    selectWorkspace: vi.fn(),
    getRememberedTenantSlug: vi.fn(),
    setRememberedTenantSlug: vi.fn(),
    setResolvedTenantSlug: vi.fn(),
  }
})

import { LoginPage } from '../pages/auth/LoginPage'
import {
  discoverTenant,
  getRememberedTenantSlug,
  loginPassword,
  selectWorkspace,
  setRememberedTenantSlug,
} from '../api/tenantAuthApi'

const mocked = vi.mocked

const ACTIVE_TENANT = {
  slug: 'acme',
  name: 'Acme Corp',
  status: 'active' as const,
  sign_in_ready: true,
}

const SESSION = {
  access_token: 'session-token',
  token_type: 'bearer' as const,
  tenant_id: 't-acme',
  tenant_slug: 'acme',
  tenant_name: 'Acme Corp',
  your_role: 'platform_admin' as const,
}

const BETA_SESSION = {
  ...SESSION,
  access_token: 'beta-token',
  tenant_id: 't-beta',
  tenant_slug: 'beta',
  tenant_name: 'Beta Ltd',
  your_role: 'member' as const,
}

const SELECTION = {
  requires_workspace_selection: true as const,
  selection_token: 'selection-credential',
  workspaces: [
    {
      tenant_id: 't-acme',
      tenant_slug: 'acme',
      tenant_name: 'Acme Corp',
      your_role: 'platform_admin' as const,
      is_default: false,
    },
    {
      tenant_id: 't-beta',
      tenant_slug: 'beta',
      tenant_name: 'Beta Ltd',
      your_role: 'member' as const,
      is_default: true,
    },
  ],
}

function renderLogin(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/:slug/login" element={<LoginPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function fillCredentials(email = 'owner@acme.io', password = 'Secret123') {
  fireEvent.change(screen.getByLabelText('auth.email'), { target: { value: email } })
  fireEvent.change(screen.getByLabelText('auth.password'), { target: { value: password } })
  fireEvent.click(screen.getByTestId('login-password-submit'))
}

describe('LoginPage — workspace sign-in', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    mocked(getRememberedTenantSlug).mockReturnValue(null)
    mocked(discoverTenant).mockResolvedValue({
      multi_tenancy_enabled: true,
      tenant: ACTIVE_TENANT,
    })
    mocked(loginPassword).mockResolvedValue(SESSION)
  })

  describe('public /<workspace>/login route', () => {
    it('resolves the address and shows the workspace NAME prominently', async () => {
      renderLogin('/acme/login')

      await waitFor(() => {
        expect(screen.getByTestId('workspace-login-name')).toBeDefined()
      })
      const branding = screen.getByTestId('workspace-login-name')
      expect(branding.textContent).toContain('Acme Corp')
      expect(mocked(discoverTenant)).toHaveBeenCalledWith('acme')
      // The bound workspace is the tab's tenant context
      expect(mockBindTenantSlug).toHaveBeenCalledWith('acme')
      // The password form is offered
      expect(screen.getByTestId('password-signin-form')).toBeDefined()
    })

    it('shows a recovery state (no sign-in form) for an unknown workspace', async () => {
      mocked(discoverTenant).mockResolvedValue({
        multi_tenancy_enabled: true,
        tenant: null,
      })
      renderLogin('/ghost/login')

      await waitFor(() => {
        expect(screen.getByTestId('workspace-recovery')).toBeDefined()
      })
      expect(screen.queryByTestId('password-signin-form')).toBeNull()
      expect(
        screen.getByTestId('workspace-recovery-signin-elsewhere').getAttribute('href'),
      ).toBe('/login')
      expect(mockSetToken).not.toHaveBeenCalled()
    })

    it('shows an unavailable recovery state for a suspended workspace', async () => {
      mocked(discoverTenant).mockResolvedValue({
        multi_tenancy_enabled: true,
        tenant: { ...ACTIVE_TENANT, status: 'suspended' },
      })
      renderLogin('/acme/login')

      await waitFor(() => {
        expect(screen.getByTestId('workspace-recovery')).toBeDefined()
      })
      expect(
        screen.getByText(/auth\.workspaceLogin\.recovery\.unavailableTitle/),
      ).toBeDefined()
      expect(screen.queryByTestId('password-signin-form')).toBeNull()
    })

    it('signs in as a platform user directly when no workspace is stored', async () => {
      renderLogin('/login')

      // The platform-user form is the default; the workspace finder is optional.
      await waitFor(() => {
        expect(screen.getByTestId('password-signin-form')).toBeDefined()
      })
      expect(screen.queryByTestId('workspace-finder-form')).toBeNull()
      expect(screen.queryByTestId('workspace-login-name')).toBeNull()

      fireEvent.click(screen.getByTestId('open-workspace-finder'))
      await waitFor(() => {
        expect(screen.getByTestId('workspace-finder-form')).toBeDefined()
      })
    })

    it('highlights the remembered workspace name without hiding the form', async () => {
      mocked(getRememberedTenantSlug).mockReturnValue('acme')
      renderLogin('/login')

      await waitFor(() => {
        expect(screen.getByTestId('workspace-login-name')).toBeDefined()
      })
      expect(screen.getByTestId('workspace-login-name').textContent).toContain(
        'Acme Corp',
      )
      expect(screen.getByTestId('password-signin-form')).toBeDefined()
    })
  })

  describe('password sign-in with a resolved workspace', () => {
    it('enters directly for a single membership (session response)', async () => {
      renderLogin('/acme/login')
      await waitFor(() => expect(screen.getByTestId('password-signin-form')).toBeDefined())

      fillCredentials()

      await waitFor(() => {
        expect(mocked(loginPassword)).toHaveBeenCalledWith(
          'owner@acme.io',
          'Secret123',
          'acme',
        )
        expect(mockSetToken).toHaveBeenCalledWith('session-token')
        expect(mockNavigate).toHaveBeenCalledWith('/dashboard', { replace: true })
      })
      expect(screen.queryByTestId('workspace-chooser')).toBeNull()
    })

    it('shows the chooser for multiple memberships and enters the chosen workspace', async () => {
      mocked(loginPassword).mockResolvedValue(SELECTION)
      mocked(selectWorkspace).mockResolvedValue(BETA_SESSION)
      renderLogin('/acme/login')
      await waitFor(() => expect(screen.getByTestId('password-signin-form')).toBeDefined())

      fillCredentials()

      await waitFor(() => {
        expect(screen.getByTestId('workspace-chooser')).toBeDefined()
      })
      // The credential form (and the password in it) is gone while choosing.
      expect(screen.queryByTestId('password-signin-form')).toBeNull()
      expect(screen.queryByLabelText('auth.password')).toBeNull()
      expect(localStorage.getItem('access_token')).toBeNull()

      const chooser = screen.getByTestId('workspace-chooser')
      expect(within(chooser).getByText('Acme Corp')).toBeDefined()
      expect(within(chooser).getByText(/Beta Ltd/)).toBeDefined()
      // The default workspace is marked
      expect(within(chooser).getByText('auth.tenantPicker.default')).toBeDefined()

      fireEvent.click(screen.getByTestId('workspace-option-beta'))

      await waitFor(() => {
        expect(mocked(selectWorkspace)).toHaveBeenCalledWith(
          'selection-credential',
          'beta',
        )
        expect(mockSetToken).toHaveBeenCalledWith('beta-token')
        expect(mockNavigate).toHaveBeenCalledWith('/dashboard', { replace: true })
      })
    })

    it('returns to the credential form when the selection credential is refused', async () => {
      mocked(loginPassword).mockResolvedValue(SELECTION)
      mocked(selectWorkspace).mockRejectedValue(new Error('Selection expired'))
      renderLogin('/acme/login')
      await waitFor(() => expect(screen.getByTestId('password-signin-form')).toBeDefined())

      fillCredentials()
      await waitFor(() => expect(screen.getByTestId('workspace-chooser')).toBeDefined())

      fireEvent.click(screen.getByTestId('workspace-option-beta'))
      await waitFor(() => {
        expect(screen.getByTestId('workspace-chooser-error')).toBeDefined()
      })
      expect(screen.getByText('Selection expired')).toBeDefined()

      fireEvent.click(screen.getByTestId('workspace-chooser-back'))
      await waitFor(() => {
        expect(screen.getByTestId('password-signin-form')).toBeDefined()
      })
      expect(mockNavigate).not.toHaveBeenCalledWith('/dashboard', { replace: true })
    })
  })

  describe('"Forgot the workspace?"', () => {
    it('is reachable from the workspace finder (no address known)', async () => {
      mocked(loginPassword).mockResolvedValue(SELECTION)
      renderLogin('/login')
      // Direct sign-in is the default; open the optional workspace finder.
      await waitFor(() => {
        expect(screen.getByTestId('open-workspace-finder')).toBeDefined()
      })
      fireEvent.click(screen.getByTestId('open-workspace-finder'))
      await waitFor(() => {
        expect(screen.getByTestId('workspace-finder-form')).toBeDefined()
      })

      fireEvent.click(screen.getByTestId('forgot-workspace-link'))
      await waitFor(() => {
        expect(screen.getByTestId('password-signin-form')).toBeDefined()
        expect(screen.getByTestId('forgot-workspace-notice')).toBeDefined()
      })

      fillCredentials()
      await waitFor(() => {
        expect(mocked(loginPassword)).toHaveBeenCalledWith('owner@acme.io', 'Secret123')
        expect(screen.getByTestId('workspace-chooser')).toBeDefined()
      })
    })

    it('signs in without the workspace and reaches the chooser', async () => {
      mocked(loginPassword).mockResolvedValue(SELECTION)
      renderLogin('/acme/login')
      await waitFor(() => expect(screen.getByTestId('forgot-workspace-link')).toBeDefined())

      fireEvent.click(screen.getByTestId('forgot-workspace-link'))
      await waitFor(() => {
        expect(screen.getByTestId('forgot-workspace-notice')).toBeDefined()
      })
      // The address binding is dropped (remembered hint cleared)
      expect(mocked(setRememberedTenantSlug)).toHaveBeenCalledWith(null)

      fillCredentials()

      await waitFor(() => {
        // No workspace passed — the account's memberships decide.
        expect(mocked(loginPassword)).toHaveBeenCalledWith('owner@acme.io', 'Secret123')
        expect(screen.getByTestId('workspace-chooser')).toBeDefined()
      })
    })
  })
})
