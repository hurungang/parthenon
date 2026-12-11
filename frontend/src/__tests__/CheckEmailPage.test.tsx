/**
 * CheckEmailPage — post-registration screen (no session, honest outcome).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

vi.mock('../api/verificationApi', async () => {
  const actual = await vi.importActual<typeof import('../api/verificationApi')>(
    '../api/verificationApi',
  )
  return { ...actual, resendEmailVerification: vi.fn() }
})

import { CheckEmailPage } from '../pages/auth/CheckEmailPage'
import { resendEmailVerification } from '../api/verificationApi'

const mocked = vi.mocked

function renderPage(state?: Record<string, unknown>) {
  return render(
    <MemoryRouter
      initialEntries={[{ pathname: '/check-email', state }]}
    >
      <CheckEmailPage />
    </MemoryRouter>,
  )
}

describe('CheckEmailPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
  })

  it('shows the registered address, honest sent outcome and resend action', () => {
    renderPage({
      email: 'owner@test.dev',
      workspaceName: 'Acme Corp',
      outcome: 'sent',
    })
    expect(screen.getByTestId('check-email-address').textContent).toBe(
      'owner@test.dev',
    )
    expect(screen.getByTestId('check-email-outcome').getAttribute('data-outcome')).toBe(
      'sent',
    )
    expect(screen.getByTestId('verification-resend-button')).toBeDefined()
    expect(screen.getByText('verification.checkEmail.signInLocked')).toBeDefined()
    // No session/token is ever written by this screen.
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(sessionStorage.getItem('access_token')).toBeNull()
    expect(document.cookie).not.toContain('token')
  })

  it('is honest when the post-commit send failed', () => {
    renderPage({
      email: 'owner@test.dev',
      outcome: 'unavailable',
      detail: 'provider down',
    })
    const alert = screen.getByTestId('check-email-outcome')
    expect(alert.getAttribute('data-outcome')).toBe('unavailable')
    expect(screen.getByText('verification.checkEmail.outcome.unavailable.title')).toBeDefined()
    expect(
      screen.queryByText('verification.checkEmail.outcome.sent.title'),
    ).toBeNull()
  })

  it('renders the unknown outcome when the screen is opened directly', () => {
    renderPage(undefined)
    expect(screen.getByText('verification.checkEmail.directOpen')).toBeDefined()
    expect(
      screen.getByTestId('check-email-outcome').getAttribute('data-outcome'),
    ).toBe('unknown')
    expect(screen.getByTestId('check-email-email-input')).toBeDefined()
  })

  it('requests a resend and shows the neutral outcome', async () => {
    mocked(resendEmailVerification).mockResolvedValue({
      status: 'acknowledged',
      message: 'neutral',
      email_available: true,
      email_status: 'working',
      outcome: 'unconfirmed',
      retry_after_seconds: 30,
      next_step: 'check_inbox',
    })
    renderPage({ email: 'owner@test.dev', outcome: 'sent' })
    fireEvent.click(screen.getByTestId('verification-resend-button'))
    await waitFor(() =>
      expect(
        screen.getByTestId('verification-resend-outcome').getAttribute('data-outcome'),
      ).toBe('unconfirmed'),
    )
    expect(mocked(resendEmailVerification)).toHaveBeenCalledWith('owner@test.dev')
    expect(screen.getByTestId('verification-resend-hint').textContent).toContain(
      'verification.resend.retryIn',
    )
  })

  it('shows the throttled hint and sends nothing further after throttling', async () => {
    mocked(resendEmailVerification).mockResolvedValue({
      status: 'throttled',
      message: 'throttled',
      email_available: true,
      email_status: 'working',
      outcome: 'unconfirmed',
      retry_after_seconds: 120,
      next_step: 'check_inbox',
    })
    renderPage({ email: 'owner@test.dev', outcome: 'sent' })
    fireEvent.click(screen.getByTestId('verification-resend-button'))
    await waitFor(() =>
      expect(screen.getByTestId('verification-resend-throttled')).toBeDefined(),
    )
    const button = screen.getByTestId('verification-resend-button') as HTMLButtonElement
    expect(button.disabled).toBe(true)
  })

  it('shows a resend transport error without upgrading the outcome', async () => {
    mocked(resendEmailVerification).mockRejectedValue(new Error('network'))
    renderPage({ email: 'owner@test.dev', outcome: 'sent' })
    fireEvent.click(screen.getByTestId('verification-resend-button'))
    await waitFor(() =>
      expect(screen.getByTestId('verification-resend-error')).toBeDefined(),
    )
    expect(
      screen.getByTestId('check-email-outcome').getAttribute('data-outcome'),
    ).toBe('sent')
  })
})
