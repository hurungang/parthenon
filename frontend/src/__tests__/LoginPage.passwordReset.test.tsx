/**
 * LoginPage — forgot-password entry point and reset-mail availability note.
 *
 * The entry link opens the public reset flow only on the platform password form
 * (never on a blocked workspace). The deployment-level availability note is
 * identical for every visitor and appears only when reset mail cannot be sent.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual =
    await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({
    login: vi.fn(),
    isAuthenticated: false,
    setToken: vi.fn(),
    multiTenancyEnabled: true,
    resolvedTenant: {
      id: 't-1',
      name: 'Acme',
      slug: 'acme',
      status: 'active',
      sign_in_ready: true,
    },
    refreshProviders: vi.fn(),
    bindTenantSlug: vi.fn(),
    clearResolvedTenant: vi.fn(),
  }),
}))

vi.mock('../api/systemConfigApi', () => ({
  getIdentityProviders: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  getSuperAdminStatus: vi.fn(() =>
    Promise.resolve({ is_enabled: false, username: '', last_login_at: null }),
  ),
  superAdminLogin: vi.fn(),
}))

vi.mock('../api/tenantAuthApi', async () => {
  const actual =
    await vi.importActual<typeof import('../api/tenantAuthApi')>('../api/tenantAuthApi')
  return { ...actual, loginPassword: vi.fn(), discoverTenant: vi.fn() }
})

vi.mock('../api/verificationApi', async () => {
  const actual =
    await vi.importActual<typeof import('../api/verificationApi')>(
      '../api/verificationApi',
    )
  return { ...actual, resendEmailVerification: vi.fn() }
})

vi.mock('../api/passwordResetApi', async () => {
  const actual = await vi.importActual<typeof import('../api/passwordResetApi')>(
    '../api/passwordResetApi',
  )
  return { ...actual, getPasswordResetCapability: vi.fn() }
})

import { LoginPage } from '../pages/auth/LoginPage'
import { getPasswordResetCapability } from '../api/passwordResetApi'

const mocked = vi.mocked

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/login']}>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

function capability(available: boolean) {
  return {
    email_available: available,
    email_status: available ? ('configured_unverified' as const) : ('not_configured' as const),
    reset_link_ttl_minutes: 30,
    unavailable_message: available ? null : 'Password reset email is not available.',
  }
}

describe('LoginPage — password reset entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows the forgot-password link on the platform password form', async () => {
    mocked(getPasswordResetCapability).mockResolvedValue(capability(true))
    render(<LoginPage />, { wrapper })
    const link = await screen.findByTestId('forgot-password-link')
    expect(link.getAttribute('href')).toBe('/forgot-password')
    // Healthy deployment: no availability warning.
    expect(
      screen.queryByText('platformEmail.availability.notice.not_configured.title'),
    ).toBeNull()
  })

  it('renders the deployment-level availability note when reset mail is unavailable', async () => {
    mocked(getPasswordResetCapability).mockResolvedValue(capability(false))
    render(<LoginPage />, { wrapper })
    await waitFor(() =>
      expect(
        screen.getByText('platformEmail.availability.notice.not_configured.title'),
      ).toBeDefined(),
    )
    // The entry point remains available even when mail is down.
    expect(screen.getByTestId('forgot-password-link')).toBeDefined()
  })
})
