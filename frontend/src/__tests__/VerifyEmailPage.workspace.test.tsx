/**
 * VerifyEmailPage — workspace context on the verification landing page.
 *
 * The verification link carries `&workspace=<slug>`; the page resolves and
 * shows the workspace NAME and continues into that workspace's sign-in route.
 * A missing workspace must stay tolerated (legacy token-only links), and a
 * workspace returned by the confirmation response is preferred.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, opts?: Record<string, unknown>) =>
      opts ? `${k} ${Object.values(opts).join(' / ')}` : k,
  }),
}))

vi.mock('../api/verificationApi', async () => {
  const actual = await vi.importActual<typeof import('../api/verificationApi')>(
    '../api/verificationApi',
  )
  return { ...actual, confirmEmailVerification: vi.fn() }
})

vi.mock('../api/tenantAuthApi', async () => {
  const actual = await vi.importActual<typeof import('../api/tenantAuthApi')>(
    '../api/tenantAuthApi',
  )
  return { ...actual, discoverTenant: vi.fn() }
})

import { VerifyEmailPage } from '../pages/auth/VerifyEmailPage'
import { confirmEmailVerification } from '../api/verificationApi'
import { discoverTenant } from '../api/tenantAuthApi'

const mocked = vi.mocked

function renderPage(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <VerifyEmailPage />
    </MemoryRouter>,
  )
}

function result(status: string, extra?: Record<string, unknown>) {
  return {
    status: status as never,
    message: `message-${status}`,
    email_status: status === 'verified' ? ('verified' as const) : null,
    email_verification_required: false,
    next_step: 'sign_in' as const,
    ...extra,
  }
}

describe('VerifyEmailPage — workspace context', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocked(discoverTenant).mockResolvedValue({
      multi_tenancy_enabled: true,
      tenant: {
        slug: 'acme',
        name: 'Acme Corp',
        status: 'active',
        sign_in_ready: true,
      },
    })
  })

  it('resolves and shows the workspace name, then continues to its login', async () => {
    mocked(confirmEmailVerification).mockResolvedValue(result('verified'))
    renderPage('/verify-email?token=tok&workspace=acme')

    await waitFor(() => {
      expect(screen.getByTestId('verify-email-verified')).toBeDefined()
    })
    await waitFor(() => {
      expect(screen.getByTestId('verify-workspace-name').textContent).toContain(
        'Acme Corp',
      )
    })
    expect(mocked(discoverTenant)).toHaveBeenCalledWith('acme')
    expect(
      screen.getByTestId('verify-email-sign-in').getAttribute('href'),
    ).toBe('/acme/login')
  })

  it('prefers the workspace returned by the confirmation response', async () => {
    mocked(confirmEmailVerification).mockResolvedValue(
      result('verified', { workspace_slug: 'beta', workspace_name: 'Beta Ltd' }),
    )
    renderPage('/verify-email?token=tok&workspace=acme')

    await waitFor(() => {
      expect(screen.getByTestId('verify-workspace-name').textContent).toContain(
        'Beta Ltd',
      )
    })
    expect(
      screen.getByTestId('verify-email-sign-in').getAttribute('href'),
    ).toBe('/beta/login')
  })

  it('tolerates a missing workspace (legacy token-only link)', async () => {
    mocked(confirmEmailVerification).mockResolvedValue(result('verified'))
    renderPage('/verify-email?token=legacy')

    await waitFor(() => {
      expect(screen.getByTestId('verify-email-verified')).toBeDefined()
    })
    expect(screen.queryByTestId('verify-workspace-name')).toBeNull()
    expect(
      screen.getByTestId('verify-email-sign-in').getAttribute('href'),
    ).toBe('/login')
    expect(mocked(discoverTenant)).not.toHaveBeenCalled()
  })

  it('falls back to the address when discovery cannot name the workspace', async () => {
    mocked(discoverTenant).mockResolvedValue({
      multi_tenancy_enabled: true,
      tenant: null,
    })
    mocked(confirmEmailVerification).mockResolvedValue(result('verified'))
    renderPage('/verify-email?token=tok&workspace=ghost')

    await waitFor(() => {
      expect(screen.getByTestId('verify-workspace-name').textContent).toContain(
        'ghost',
      )
    })
    expect(
      screen.getByTestId('verify-email-sign-in').getAttribute('href'),
    ).toBe('/ghost/login')
  })
})
