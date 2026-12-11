/**
 * LoginPage — the `email_not_verified` admission refusal.
 *
 * A correct password on an unverified account renders the actionable refusal
 * with a resend, stays on the sign-in page and stores no session.  A wrong
 * password remains the generic failure (no verification detail).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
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

const mockState = vi.hoisted(() => ({
  resolvedTenant: {
    id: 't-1',
    name: 'Acme',
    slug: 'acme',
    status: 'active',
    sign_in_ready: true,
  },
}))

vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({
    login: vi.fn(),
    isAuthenticated: false,
    setToken: vi.fn(),
    multiTenancyEnabled: true,
    resolvedTenant: mockState.resolvedTenant,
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

vi.mock('../api/passwordResetApi', () => ({
  getPasswordResetCapability: vi.fn(() =>
    Promise.resolve({
      email_available: true,
      email_status: 'working',
      message: null,
    }),
  ),
  PASSWORD_RESET_CAPABILITY_QUERY_KEY: ['auth', 'password-reset-capability'],
}))

vi.mock('../api/tenantAuthApi', async () => {
  const actual =
    await vi.importActual<typeof import('../api/tenantAuthApi')>(
      '../api/tenantAuthApi',
    )
  return {
    ...actual,
    loginPassword: vi.fn(),
    discoverTenant: vi.fn(),
  }
})

vi.mock('../api/verificationApi', async () => {
  const actual =
    await vi.importActual<typeof import('../api/verificationApi')>(
      '../api/verificationApi',
    )
  return { ...actual, resendEmailVerification: vi.fn() }
})

import { LoginPage } from '../pages/auth/LoginPage'
import { loginPassword } from '../api/tenantAuthApi'
import { resendEmailVerification } from '../api/verificationApi'

const mocked = vi.mocked

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/login']}>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

function notVerifiedError() {
  return {
    response: {
      status: 403,
      data: {
        detail: {
          code: 'email_not_verified',
          message: 'Verify your email',
          email: 'owner@test.dev',
          next_step: 'verify_email',
          resend_available: true,
          retry_after_seconds: 30,
        },
      },
    },
  }
}

async function submitCredentials(password = 'Sup3rSecret') {
  const form = screen.getByTestId('password-signin-form')
  const emailInput = form.querySelector('input[type="email"]') as HTMLInputElement
  const passwordInput = form.querySelector('input[type="password"]') as HTMLInputElement
  fireEvent.change(emailInput, {
    target: { value: 'owner@test.dev' },
  })
  fireEvent.change(passwordInput, {
    target: { value: password },
  })
  fireEvent.click(screen.getByTestId('login-password-submit'))
}

describe('LoginPage email_not_verified', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
  })

  it('renders the actionable refusal, stays on sign-in and stores no token', async () => {
    mocked(loginPassword).mockRejectedValue(notVerifiedError())
    render(<LoginPage />, { wrapper })
    await waitFor(() =>
      expect(screen.getByTestId('password-signin-form')).toBeDefined(),
    )
    await submitCredentials()

    await waitFor(() =>
      expect(screen.getByTestId('email-not-verified-panel')).toBeDefined(),
    )
    expect(screen.getByText('verification.signInRefusal.title')).toBeDefined()
    expect(screen.getByText('verification.signInRefusal.notWrongPassword')).toBeDefined()
    expect(screen.getByTestId('signin-resend-button')).toBeDefined()
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(sessionStorage.getItem('access_token')).toBeNull()
    expect(mockNavigate).not.toHaveBeenCalledWith('/dashboard', expect.anything())
  })

  it('resends from the refusal and shows the neutral outcome', async () => {
    mocked(loginPassword).mockRejectedValue(notVerifiedError())
    mocked(resendEmailVerification).mockResolvedValue({
      status: 'acknowledged',
      message: 'neutral',
      email_available: true,
      email_status: 'working',
      outcome: 'unconfirmed',
      retry_after_seconds: 30,
      next_step: 'check_inbox',
    })
    render(<LoginPage />, { wrapper })
    await waitFor(() =>
      expect(screen.getByTestId('password-signin-form')).toBeDefined(),
    )
    await submitCredentials()
    await waitFor(() =>
      expect(screen.getByTestId('email-not-verified-panel')).toBeDefined(),
    )

    fireEvent.click(screen.getByTestId('signin-resend-button'))
    await waitFor(() =>
      expect(screen.getByTestId('signin-resend-outcome')).toBeDefined(),
    )
    expect(mocked(resendEmailVerification)).toHaveBeenCalledWith('owner@test.dev')
    expect(localStorage.getItem('access_token')).toBeNull()
  })

  it('keeps a wrong password generic with no verification detail', async () => {
    mocked(loginPassword).mockRejectedValue({
      response: {
        status: 401,
        data: { detail: 'Invalid email or password' },
      },
    })
    render(<LoginPage />, { wrapper })
    await waitFor(() =>
      expect(screen.getByTestId('password-signin-form')).toBeDefined(),
    )
    await submitCredentials('WrongPass1')

    await waitFor(() =>
      expect(screen.getByText('Invalid email or password')).toBeDefined(),
    )
    expect(screen.queryByTestId('email-not-verified-panel')).toBeNull()
    expect(screen.queryByText('verification.signInRefusal.title')).toBeNull()
    expect(mocked(resendEmailVerification)).not.toHaveBeenCalled()
  })
})
