/**
 * SignUpPage — registration availability gate and post-commit honesty.
 *
 * The gate is a deployment-level fact: when the probe is closed the form is not
 * offered at all; when the service refuses with 503 the page shows the same
 * closed state; a committed account whose send failed is reported honestly.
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

vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({ setToken: vi.fn(), multiTenancyEnabled: true }),
}))

vi.mock('../api/tenantAuthApi', () => ({
  registerAccount: vi.fn(),
}))

vi.mock('../api/verificationApi', async () => {
  const actual = await vi.importActual<typeof import('../api/verificationApi')>(
    '../api/verificationApi',
  )
  return {
    ...actual,
    getRegistrationAvailability: vi.fn(),
  }
})

import { SignUpPage } from '../pages/auth/SignUpPage'
import { registerAccount } from '../api/tenantAuthApi'
import { getRegistrationAvailability } from '../api/verificationApi'

const mocked = vi.mocked

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <SignUpPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function fillAndSubmit() {
  fireEvent.change(screen.getByLabelText('signup.email'), {
    target: { value: 'owner@test.dev' },
  })
  fireEvent.change(screen.getByLabelText('signup.password'), {
    target: { value: 'Sup3rSecret' },
  })
  fireEvent.change(screen.getByLabelText('signup.confirmPassword'), {
    target: { value: 'Sup3rSecret' },
  })
  fireEvent.click(screen.getByText('signup.continue'))
  fireEvent.change(screen.getByLabelText('signup.orgName'), {
    target: { value: 'Acme Corp' },
  })
  fireEvent.click(screen.getByTestId('signup-submit'))
}

describe('SignUpPage verification gate', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    mocked(getRegistrationAvailability).mockResolvedValue({
      registration_open: true,
      email_available: true,
      email_status: 'working',
      reason: null,
      message: null,
    })
  })

  it('does not offer the form when the probe reports a closed gate', async () => {
    mocked(getRegistrationAvailability).mockResolvedValue({
      registration_open: false,
      email_available: false,
      email_status: 'not_configured',
      reason: 'not_configured',
      message: 'verification email unavailable',
    })
    renderPage()
    await waitFor(() =>
      expect(screen.getByTestId('signup-gate-closed')).toBeDefined(),
    )
    expect(screen.queryByTestId('signup-step-account')).toBeNull()
    expect(screen.queryByTestId('signup-submit')).toBeNull()
    expect(
      screen.getByText('verification.registrationUnavailable.title'),
    ).toBeDefined()
  })

  it('shows the same closed state when the service refuses with 503', async () => {
    mocked(registerAccount).mockRejectedValue({
      response: {
        status: 503,
        data: {
          detail: {
            code: 'registration_unavailable',
            reason: 'failing',
            message: 'verification email cannot be sent',
          },
        },
      },
    })
    renderPage()
    await waitFor(() =>
      expect(screen.getByTestId('signup-step-account')).toBeDefined(),
    )
    await fillAndSubmit()
    await waitFor(() =>
      expect(screen.getByTestId('signup-gate-closed')).toBeDefined(),
    )
    expect(mocked(registerAccount)).toHaveBeenCalledTimes(1)
    expect(mockNavigate).not.toHaveBeenCalled()
  })

  it('routes to check-email with the honest unavailable outcome on post-commit failure', async () => {
    mocked(registerAccount).mockResolvedValue({
      tenant_id: 't-1',
      name: 'Acme Corp',
      slug: 'acme-corp',
      your_role: 'tenant_admin',
      is_root: true,
      email: 'owner@test.dev',
      email_status: 'unverified',
      verification_required: true,
      verification: { outcome: 'unavailable', detail: 'provider down' },
      next_step: 'check_email',
    })
    renderPage()
    await waitFor(() =>
      expect(screen.getByTestId('signup-step-account')).toBeDefined(),
    )
    await fillAndSubmit()
    await waitFor(() =>
      expect(mockNavigate).toHaveBeenCalledWith('/check-email', {
        replace: true,
        state: {
          email: 'owner@test.dev',
          workspaceName: 'Acme Corp',
          workspaceSlug: 'acme-corp',
          outcome: 'unavailable',
          detail: 'provider down',
        },
      }),
    )
    expect(localStorage.getItem('access_token')).toBeNull()
  })
})
