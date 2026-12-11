/**
 * ForgotPasswordPage — neutral confirmation and degraded states.
 *
 * The confirmation must be identical for a known and an unknown address (the
 * page never learns which it was); throttling is a visible 429 panel; an
 * unavailable deployment renders the honest unavailable state (never a fake
 * "sent"); a federated address is routed to the identity provider.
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
  useAuthStore: () => ({ login: vi.fn(), availableProviders: [] }),
}))

vi.mock('../api/passwordResetApi', async () => {
  const actual = await vi.importActual<typeof import('../api/passwordResetApi')>(
    '../api/passwordResetApi',
  )
  return {
    ...actual,
    getPasswordResetCapability: vi.fn(),
    requestPasswordReset: vi.fn(),
  }
})

import { ForgotPasswordPage } from '../pages/auth/ForgotPasswordPage'
import {
  getPasswordResetCapability,
  requestPasswordReset,
} from '../api/passwordResetApi'

const mocked = vi.mocked

function capability(available: boolean) {
  return {
    email_available: available,
    email_status: available ? ('configured_unverified' as const) : ('not_configured' as const),
    reset_link_ttl_minutes: 30,
    unavailable_message: available ? null : 'Password reset email is not available.',
  }
}

function acknowledged(available = true) {
  return {
    status: 'acknowledged' as const,
    message: 'If an account exists for this address, a password reset link will be sent.',
    next_step: 'check_inbox' as const,
    email_available: available,
    unavailable_message: available ? null : 'Password reset email is not available.',
    reset_link_ttl_minutes: 30,
  }
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/forgot-password']}>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

async function submitEmail(email: string) {
  const input = screen
    .getByTestId('forgot-email-input')
    .querySelector('input') as HTMLInputElement
  fireEvent.change(input, { target: { value: email } })
  fireEvent.click(screen.getByTestId('forgot-submit'))
}

describe('ForgotPasswordPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocked(getPasswordResetCapability).mockResolvedValue(capability(true))
  })

  it('shows the neutral confirmation for a known address', async () => {
    mocked(requestPasswordReset).mockResolvedValue(acknowledged())
    render(<ForgotPasswordPage />, { wrapper })
    await waitFor(() => expect(screen.getByTestId('forgot-password-form')).toBeDefined())
    await submitEmail('known@example.test')
    await waitFor(() => expect(screen.getByTestId('forgot-confirmation')).toBeDefined())
    expect(mocked(requestPasswordReset)).toHaveBeenCalledWith('known@example.test')
    expect(screen.getByText('passwordReset.confirmation.title')).toBeDefined()
  })

  it('shows the identical confirmation for an unknown address', async () => {
    // The API deliberately returns the same acknowledgement shape for an
    // unknown address; the page must render it indistinguishably.
    mocked(requestPasswordReset).mockResolvedValue(acknowledged())
    render(<ForgotPasswordPage />, { wrapper })
    await waitFor(() => expect(screen.getByTestId('forgot-password-form')).toBeDefined())
    await submitEmail('nobody@example.test')
    await waitFor(() => expect(screen.getByTestId('forgot-confirmation')).toBeDefined())
    expect(screen.getByTestId('forgot-confirmation').textContent).toContain(
      'passwordReset.confirmation.title',
    )
  })

  it('renders the unavailable state (never a fake success)', async () => {
    mocked(getPasswordResetCapability).mockResolvedValue(capability(false))
    mocked(requestPasswordReset).mockResolvedValue(acknowledged(false))
    render(<ForgotPasswordPage />, { wrapper })
    await waitFor(() => expect(screen.getByTestId('forgot-password-form')).toBeDefined())
    // The deployment-level availability notice is rendered above the form.
    expect(
      await screen.findByText('platformEmail.availability.notice.not_configured.title'),
    ).toBeDefined()
    await submitEmail('anyone@example.test')
    await waitFor(() => expect(screen.getByTestId('forgot-unavailable')).toBeDefined())
    expect(screen.queryByTestId('forgot-confirmation')).toBeNull()
  })

  it('renders the throttled panel with a retry hint', async () => {
    mocked(requestPasswordReset).mockRejectedValue({
      response: {
        status: 429,
        data: {
          detail: { code: 'source_throttled', retry_after_seconds: 120, message: 'slow down' },
        },
      },
    })
    render(<ForgotPasswordPage />, { wrapper })
    await waitFor(() => expect(screen.getByTestId('forgot-password-form')).toBeDefined())
    await submitEmail('anyone@example.test')
    await waitFor(() => expect(screen.getByTestId('forgot-throttled')).toBeDefined())
    expect(screen.getByText('passwordReset.throttled.title')).toBeDefined()
  })

  it('routes a federated address to the identity provider', async () => {
    mocked(requestPasswordReset).mockResolvedValue({
      ...acknowledged(),
      status: 'use_identity_provider',
      next_step: 'use_identity_provider',
      message: 'This account is managed by an identity provider.',
    })
    render(<ForgotPasswordPage />, { wrapper })
    await waitFor(() => expect(screen.getByTestId('forgot-password-form')).toBeDefined())
    await submitEmail('federated@example.test')
    await waitFor(() => expect(screen.getByTestId('forgot-federated')).toBeDefined())
    expect(screen.getByText('passwordReset.federated.title')).toBeDefined()
  })

  it('rejects an invalid address before calling the API', async () => {
    render(<ForgotPasswordPage />, { wrapper })
    await waitFor(() => expect(screen.getByTestId('forgot-password-form')).toBeDefined())
    await submitEmail('not-an-email')
    await waitFor(() =>
      expect(screen.getByText('passwordReset.request.emailError')).toBeDefined(),
    )
    expect(mocked(requestPasswordReset)).not.toHaveBeenCalled()
  })
})
