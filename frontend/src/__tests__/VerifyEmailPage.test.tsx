/**
 * VerifyEmailPage — public verification result panels (no session).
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
  return { ...actual, confirmEmailVerification: vi.fn() }
})

import { VerifyEmailPage } from '../pages/auth/VerifyEmailPage'
import { confirmEmailVerification } from '../api/verificationApi'

const mocked = vi.mocked

function renderPage(token?: string) {
  const target = token
    ? `/verify-email?token=${encodeURIComponent(token)}`
    : '/verify-email'
  return render(
    <MemoryRouter initialEntries={[target]}>
      <VerifyEmailPage />
    </MemoryRouter>,
  )
}

function result(status: string, nextStep: 'sign_in' | 'request_new_link') {
  return {
    status: status as never,
    message: `message-${status}`,
    email_status: status === 'verified' ? ('verified' as const) : null,
    email_verification_required: nextStep !== 'sign_in',
    next_step: nextStep,
  }
}

describe('VerifyEmailPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
  })

  it('renders the missing-token panel instead of an error page', () => {
    renderPage()
    expect(screen.getByTestId('verify-email-missing')).toBeDefined()
    expect(screen.getByText('verification.result.missingToken.title')).toBeDefined()
    expect(screen.getByText('verification.result.requestNewLink')).toBeDefined()
  })

  it('renders success, directs to sign in, and stores no token', async () => {
    mocked(confirmEmailVerification).mockResolvedValue(result('verified', 'sign_in'))
    renderPage('raw-token-value')
    await waitFor(() =>
      expect(screen.getByTestId('verify-email-verified')).toBeDefined(),
    )
    expect(vi.mocked(confirmEmailVerification).mock.calls[0][0]).toBe(
      'raw-token-value',
    )
    expect(screen.getByTestId('verify-email-sign-in')).toBeDefined()
    expect(screen.queryByTestId('verify-email-request-new')).toBeNull()
    // The raw token never reaches storage.
    expect(JSON.stringify(localStorage)).not.toContain('raw-token-value')
    expect(JSON.stringify(sessionStorage)).not.toContain('raw-token-value')
  })

  it('renders already-verified as an admitted result', async () => {
    mocked(confirmEmailVerification).mockResolvedValue(
      result('already_verified', 'sign_in'),
    )
    renderPage('used-token')
    await waitFor(() =>
      expect(screen.getByTestId('verify-email-already_verified')).toBeDefined(),
    )
    expect(screen.getByTestId('verify-email-sign-in')).toBeDefined()
  })

  it.each(['expired', 'consumed', 'superseded', 'unknown'])(
    'renders the %s refusal with a request-new-link route',
    async (status) => {
      mocked(confirmEmailVerification).mockResolvedValue(
        result(status, 'request_new_link'),
      )
      renderPage(`${status}-token`)
      await waitFor(() =>
        expect(screen.getByTestId(`verify-email-${status}`)).toBeDefined(),
      )
      expect(screen.getByTestId('verify-email-request-new')).toBeDefined()
      expect(screen.queryByTestId('verify-email-sign-in')).toBeNull()
    },
  )

  it('shows a retryable error when the request fails in transport', async () => {
    mocked(confirmEmailVerification)
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce(result('verified', 'sign_in'))
    renderPage('retry-token')
    await waitFor(() =>
      expect(screen.getByTestId('verify-email-error')).toBeDefined(),
    )
    fireEvent.click(screen.getByTestId('verify-email-retry'))
    await waitFor(() =>
      expect(screen.getByTestId('verify-email-verified')).toBeDefined(),
    )
    expect(vi.mocked(confirmEmailVerification).mock.calls.length).toBe(2)
  })
})
