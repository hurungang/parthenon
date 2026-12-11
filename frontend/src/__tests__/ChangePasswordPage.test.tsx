/**
 * ChangePasswordPage — account-wide change, inline refusal, token replacement.
 *
 * A wrong current password is rendered **inline** (400, not 401) without a
 * sign-out; the account-wide notice is shown before the change; success stores
 * the re-minted token and reports the true mail outcome; a federated session is
 * routed to the provider.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual =
    await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

const mockSetToken = vi.fn()
const mockClaims = vi.hoisted(() => ({
  value: {
    sub: 'platform_account:x',
    email: 'owner@example.test',
    platform_account: true,
  } as Record<string, unknown>,
}))
vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({ claims: mockClaims.value, setToken: mockSetToken }),
}))

vi.mock('../api/passwordResetApi', async () => {
  const actual = await vi.importActual<typeof import('../api/passwordResetApi')>(
    '../api/passwordResetApi',
  )
  return { ...actual, changePassword: vi.fn() }
})

import { ChangePasswordPage } from '../pages/settings/ChangePasswordPage'
import { changePassword } from '../api/passwordResetApi'

const mocked = vi.mocked

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/settings/security']}>
      <ChangePasswordPage />
    </MemoryRouter>,
  )
}

function fill(current: string, next = 'NewPassword1', confirm = 'NewPassword1') {
  const setValue = (testId: string, value: string) => {
    const input = screen.getByTestId(testId).querySelector('input') as HTMLInputElement
    fireEvent.change(input, { target: { value } })
  }
  setValue('change-current-password', current)
  setValue('change-new-password', next)
  setValue('change-confirm-password', confirm)
  fireEvent.click(screen.getByTestId('change-password-submit'))
}

function changed() {
  return {
    status: 'changed' as const,
    access_token: 'reminted-token',
    token_type: 'bearer' as const,
    credential_version: 2,
    account_wide: true,
    note: 'This change applies to your account everywhere.',
    delivery: {
      outcome: 'unavailable' as const,
      detail: 'not configured',
      delivery_id: null,
    },
    email_status: 'verified' as const,
    email_verification_required: false,
  }
}

describe('ChangePasswordPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockClaims.value = {
      sub: 'platform_account:x',
      email: 'owner@example.test',
      platform_account: true,
    }
  })

  it('shows the account-wide notice before the change', () => {
    renderPage()
    expect(screen.getByTestId('change-password-form')).toBeDefined()
    expect(screen.getByText('changePassword.accountWideTitle')).toBeDefined()
    expect(screen.getByText('changePassword.accountWideBody')).toBeDefined()
  })

  it('renders a wrong current password inline without signing out', async () => {
    mocked(changePassword).mockRejectedValue({
      response: {
        status: 400,
        data: { detail: { code: 'invalid_current_password', message: 'incorrect' } },
      },
    })
    renderPage()
    fill('WrongPassword1')
    await waitFor(() =>
      expect(screen.getByText('changePassword.currentPasswordIncorrect')).toBeDefined(),
    )
    // Stays on the form; no token replaced, no navigation to sign-in.
    expect(screen.getByTestId('change-password-form')).toBeDefined()
    expect(mockSetToken).not.toHaveBeenCalled()
    expect(mockNavigate).not.toHaveBeenCalledWith('/login')
  })

  it('renders a weak-password refusal', async () => {
    mocked(changePassword).mockRejectedValue({
      response: {
        status: 422,
        data: { detail: { code: 'weak_password', message: 'weak', reason: 'short' } },
      },
    })
    renderPage()
    fill('OldPassword1')
    await waitFor(() => expect(screen.getByText('changePassword.weakPassword')).toBeDefined())
  })

  it('stores the re-minted token and reports the honest delivery outcome', async () => {
    mocked(changePassword).mockResolvedValue(changed())
    renderPage()
    fill('OldPassword1')
    await waitFor(() => expect(screen.getByTestId('change-password-success')).toBeDefined())
    // The acting session keeps working: the returned token replaces the stored one.
    expect(mockSetToken).toHaveBeenCalledWith('reminted-token')
    // The mail outcome is reported truthfully (not upgraded to "sent").
    expect(
      screen.getByTestId('change-mail-delivery').getAttribute('data-outcome'),
    ).toBe('unavailable')
  })

  it('routes a federated session to the identity provider', () => {
    mockClaims.value = {
      sub: 'oidc:x',
      email: 'federated@example.test',
      // no platform_account marker — provider-owned
    }
    renderPage()
    expect(screen.getByTestId('federated-password-notice')).toBeDefined()
    expect(screen.queryByTestId('change-password-form')).toBeNull()
  })

  it('catches a confirmation mismatch before submitting', async () => {
    renderPage()
    fill('OldPassword1', 'NewPassword1', 'Different1')
    await waitFor(() =>
      expect(screen.getByText('changePassword.matchError')).toBeDefined(),
    )
    expect(mocked(changePassword)).not.toHaveBeenCalled()
  })
})
