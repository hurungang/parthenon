/**
 * ResetPasswordPage — token redemption states and session teardown.
 *
 * The raw token is read from the URL once and never stored; success clears the
 * local session (the credential-generation bump signed every session out) and
 * issues no session; expired/used/superseded/revoked/invalid links each render
 * their own panel; a weak candidate keeps the token usable; an unverified
 * account shows the verification block with a resend action.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const mockClearSession = vi.fn()
const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual =
    await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({ clearSession: mockClearSession }),
}))

vi.mock('../hooks/useVerificationResend', () => ({
  useVerificationResend: () => ({
    sending: false,
    outcome: null,
    status: null,
    emailAvailable: null,
    retryAfterSeconds: 0,
    throttled: false,
    error: null,
    canResend: true,
    resend: vi.fn(),
  }),
}))

vi.mock('../api/passwordResetApi', async () => {
  const actual = await vi.importActual<typeof import('../api/passwordResetApi')>(
    '../api/passwordResetApi',
  )
  return { ...actual, redeemPasswordReset: vi.fn() }
})

import { ResetPasswordPage } from '../pages/auth/ResetPasswordPage'
import { redeemPasswordReset } from '../api/passwordResetApi'

const mocked = vi.mocked

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ResetPasswordPage />
    </MemoryRouter>,
  )
}

async function fillAndSubmit(newPassword = 'Password1', confirm = 'Password1') {
  const setValue = (testId: string, value: string) => {
    const input = screen.getByTestId(testId).querySelector('input') as HTMLInputElement
    fireEvent.change(input, { target: { value } })
  }
  setValue('reset-new-password', newPassword)
  setValue('reset-confirm-password', confirm)
  fireEvent.click(screen.getByTestId('reset-submit'))
}

function success(verificationRequired = false) {
  return {
    status: 'completed' as const,
    credential_version: 1,
    email_status: verificationRequired ? ('unverified' as const) : ('verified' as const),
    email_verification_required: verificationRequired,
    next_step: verificationRequired ? ('verify_email' as const) : ('sign_in' as const),
    message: 'Your password has been reset.',
    delivery: {
      outcome: 'sent' as const,
      detail: null,
      delivery_id: 'd-1',
    },
  }
}

describe('ResetPasswordPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
  })

  it('shows the form for a valid-looking token', () => {
    renderAt('/reset-password?token=abc123')
    expect(screen.getByTestId('reset-password-form')).toBeDefined()
  })

  it('success clears the local session and stores no token', async () => {
    mocked(redeemPasswordReset).mockResolvedValue(success())
    renderAt('/reset-password?token=abc123')
    await fillAndSubmit()
    await waitFor(() => expect(screen.getByTestId('reset-password-success')).toBeDefined())
    expect(mockClearSession).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(sessionStorage.getItem('access_token')).toBeNull()
    // No session/token is minted on the success surface.
    expect(screen.queryByTestId('reset-password-success')?.textContent).not.toContain(
      'access_token',
    )
  })

  it.each([
    ['reset_link_expired', 'reset-password-expired'],
    ['reset_link_used', 'reset-password-used'],
    ['reset_link_superseded', 'reset-password-superseded'],
    ['reset_link_revoked', 'reset-password-revoked'],
  ])('renders the %s link state', async (code, testId) => {
    mocked(redeemPasswordReset).mockRejectedValue({
      response: { status: 410, data: { detail: { code, message: 'gone' } } },
    })
    renderAt('/reset-password?token=abc123')
    await fillAndSubmit()
    await waitFor(() => expect(screen.getByTestId(testId)).toBeDefined())
    expect(screen.getByTestId('reset-request-new-link')).toBeDefined()
  })

  it('renders the unusable panel when the token is missing', () => {
    renderAt('/reset-password')
    expect(screen.getByTestId('reset-password-invalid')).toBeDefined()
  })

  it('keeps the token usable when the server rejects a weak password', async () => {
    mocked(redeemPasswordReset).mockRejectedValue({
      response: {
        status: 422,
        data: { detail: { code: 'weak_password', message: 'weak', reason: 'too short' } },
      },
    })
    renderAt('/reset-password?token=abc123')
    await fillAndSubmit('Password1', 'Password1')
    await waitFor(() =>
      expect(screen.getByText('passwordReset.reset.weakPassword')).toBeDefined(),
    )
    // The form (and the token it holds) survives.
    expect(screen.getByTestId('reset-password-form')).toBeDefined()
  })

  it('catches a confirmation mismatch before submitting', async () => {
    renderAt('/reset-password?token=abc123')
    const setValue = (testId: string, value: string) => {
      const input = screen.getByTestId(testId).querySelector('input') as HTMLInputElement
      fireEvent.change(input, { target: { value } })
    }
    setValue('reset-new-password', 'Password1')
    setValue('reset-confirm-password', 'Different1')
    fireEvent.click(screen.getByTestId('reset-submit'))
    await waitFor(() =>
      expect(screen.getByText('passwordReset.reset.matchError')).toBeDefined(),
    )
    expect(mocked(redeemPasswordReset)).not.toHaveBeenCalled()
  })

  it('shows the verification block and resend for an unverified account', async () => {
    mocked(redeemPasswordReset).mockResolvedValue(success(true))
    renderAt('/reset-password?token=abc123')
    await fillAndSubmit()
    await waitFor(() => expect(screen.getByTestId('reset-password-success')).toBeDefined())
    expect(screen.getByTestId('reset-verification-required')).toBeDefined()
    expect(screen.getByTestId('reset-resend-verification')).toBeDefined()
  })

  it('renders the federated notice for a provider-owned account', async () => {
    mocked(redeemPasswordReset).mockRejectedValue({
      response: {
        status: 409,
        data: { detail: { code: 'federated_account', message: 'provider-owned' } },
      },
    })
    renderAt('/reset-password?token=abc123')
    await fillAndSubmit()
    await waitFor(() => expect(screen.getByTestId('reset-password-federated')).toBeDefined())
  })
})
