/**
 * AccountSettingsPage — verified-only account view.
 *
 * A verified account sees the badge and verified time.  There is no
 * dismissible unverified prompt anywhere (an unverified account cannot reach
 * this page); a federated account resolves provider-owned.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string) => k,
    i18n: { language: 'en' },
  }),
}))

vi.mock('../stores/authStore', () => ({
  useAuthStore: () => ({
    claims: {
      sub: 'platform_account:1',
      email: 'owner@test.dev',
      name: 'Owner',
      platform_role: 'tenant_admin',
    },
    activeTenant: null,
  }),
}))

vi.mock('../api/verificationApi', async () => {
  const actual = await vi.importActual<typeof import('../api/verificationApi')>(
    '../api/verificationApi',
  )
  return { ...actual, getEmailVerificationStatus: vi.fn() }
})

import { AccountSettingsPage } from '../pages/account/AccountSettingsPage'
import { getEmailVerificationStatus } from '../api/verificationApi'

const mocked = vi.mocked

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

describe('AccountSettingsPage', () => {
  beforeEach(() => vi.clearAllMocks())

  it('renders the verified badge, verified time and no verification prompt', async () => {
    mocked(getEmailVerificationStatus).mockResolvedValue({
      provider_owned: false,
      email: 'owner@test.dev',
      email_status: 'verified',
      email_verified_at: '2026-01-01T12:00:00Z',
      verification_required: false,
      has_pending_request: false,
      resend_available: false,
      retry_after_seconds: null,
    })
    render(<AccountSettingsPage />, { wrapper })
    await waitFor(() =>
      expect(screen.getByTestId('account-verified-badge')).toBeDefined(),
    )
    expect(screen.getByText('account.verified')).toBeDefined()
    expect(screen.getByTestId('account-email').textContent).toBe('owner@test.dev')
    expect(screen.getByTestId('account-verified-at').textContent).not.toBe(
      'account.verifiedAtUnknown',
    )
    expect(screen.getByText('account.verifiedNotice.title')).toBeDefined()
    // No advisory unverified surface exists.
    expect(screen.queryByText('account.verifyPrompt.title')).toBeNull()
    expect(screen.queryByText('account.dismiss')).toBeNull()
  })

  it('renders provider-owned for a federated account', async () => {
    mocked(getEmailVerificationStatus).mockResolvedValue({
      provider_owned: true,
      email: 'federated@test.dev',
      email_status: 'provider_owned',
      email_verified_at: null,
      verification_required: false,
      has_pending_request: false,
      resend_available: false,
      retry_after_seconds: null,
    })
    render(<AccountSettingsPage />, { wrapper })
    await waitFor(() =>
      expect(screen.getByTestId('account-provider-owned')).toBeDefined(),
    )
    expect(screen.getByText('account.providerOwnedTitle')).toBeDefined()
    expect(screen.queryByTestId('account-verified-badge')).toBeNull()
    expect(screen.queryByText('account.verifiedAtUnknown')).toBeNull()
  })

  it('renders no dismissible banner even if an unverified payload arrives', async () => {
    mocked(getEmailVerificationStatus).mockResolvedValue({
      provider_owned: false,
      email: 'owner@test.dev',
      email_status: 'unverified',
      email_verified_at: null,
      verification_required: true,
      has_pending_request: false,
      resend_available: true,
      retry_after_seconds: null,
    })
    render(<AccountSettingsPage />, { wrapper })
    await waitFor(() =>
      expect(screen.getByTestId('account-email')).toBeDefined(),
    )
    expect(screen.queryByTestId('account-verified-badge')).toBeNull()
    expect(document.querySelector('[role="alert"]')).not.toBeNull()
    expect(screen.queryByText('account.dismiss')).toBeNull()
    expect(screen.queryByText('account.continueAnyway')).toBeNull()
    expect(screen.queryByRole('button', { name: /dismiss/i })).toBeNull()
  })
})
