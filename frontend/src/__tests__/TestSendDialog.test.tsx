/**
 * TestSendDialog — one real test message and its honest outcome.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

vi.mock('../api/platformEmailApi', async () => {
  const actual = await vi.importActual<typeof import('../api/platformEmailApi')>(
    '../api/platformEmailApi',
  )
  return { ...actual, sendPlatformEmailTest: vi.fn() }
})

import { TestSendDialog } from '../components/platform/TestSendDialog'
import { sendPlatformEmailTest } from '../api/platformEmailApi'
import type { PlatformEmailIntegrationRead } from '../api/platformEmailApi'

const mocked = vi.mocked
const onClose = vi.fn()

const integration: PlatformEmailIntegrationRead = {
  configured: true,
  enabled: true,
  provider_family: 'smtp',
  sender_address: 'platform@example.test',
  sender_name: 'Platform Mail',
  settings: { smtp_host: 'smtp.test.local', smtp_port: '2525', smtp_username: 'relay' },
  secret_configured: { smtp_password: true },
  availability: {
    status: 'configured_unverified',
    last_success_at: null,
    last_failure_at: null,
    last_failure_reason: null,
    last_tested_at: null,
  },
  last_tested_at: null,
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function renderDialog(value: PlatformEmailIntegrationRead | null = integration) {
  return render(<TestSendDialog open integration={value} onClose={onClose} />, {
    wrapper,
  })
}

describe('TestSendDialog', () => {
  beforeEach(() => vi.clearAllMocks())

  it('shows the effective sender and provider', () => {
    renderDialog()
    expect(
      screen.getByText('Platform Mail <platform@example.test>'),
    ).toBeDefined()
    expect(screen.getByText('platformEmail.providerFamilies.smtp')).toBeDefined()
  })

  it('rejects a malformed recipient before calling the API', () => {
    renderDialog()
    fireEvent.change(screen.getByLabelText(/platformEmail.test.recipient/), {
      target: { value: 'not-an-email' },
    })
    fireEvent.click(screen.getByText('platformEmail.test.send'))
    expect(screen.getByText('platformEmail.test.invalidRecipient')).toBeDefined()
    expect(mocked(sendPlatformEmailTest)).not.toHaveBeenCalled()
  })

  it('reports success with the new last-test time', async () => {
    mocked(sendPlatformEmailTest).mockResolvedValue({
      status: 'sent',
      error: null,
      delivery_id: 'd-1',
      availability: {
        status: 'working',
        last_success_at: '2026-02-02T09:00:00Z',
        last_failure_at: null,
        last_failure_reason: null,
        last_tested_at: '2026-02-02T09:00:00Z',
      },
    })
    renderDialog()
    fireEvent.change(screen.getByLabelText(/platformEmail.test.recipient/), {
      target: { value: 'ops@example.test' },
    })
    fireEvent.click(screen.getByText('platformEmail.test.send'))
    await waitFor(() =>
      expect(screen.getByText('platformEmail.test.sentTitle')).toBeDefined(),
    )
    expect(mocked(sendPlatformEmailTest)).toHaveBeenCalledWith('ops@example.test')
    expect(screen.getByText(/platformEmail.test.sentBody/)).toBeDefined()
  })

  it('reports the provider reason on failure and no success copy', async () => {
    mocked(sendPlatformEmailTest).mockResolvedValue({
      status: 'failed',
      error: '550 mailbox unavailable',
      delivery_id: 'd-2',
      availability: {
        status: 'failing',
        last_success_at: null,
        last_failure_at: '2026-02-02T09:00:00Z',
        last_failure_reason: '550 mailbox unavailable',
        last_tested_at: '2026-02-02T09:00:00Z',
      },
    })
    renderDialog()
    fireEvent.change(screen.getByLabelText(/platformEmail.test.recipient/), {
      target: { value: 'ops@example.test' },
    })
    fireEvent.click(screen.getByText('platformEmail.test.send'))
    await waitFor(() =>
      expect(screen.getByText('platformEmail.test.failedTitle')).toBeDefined(),
    )
    expect(screen.getByText('platformEmail.test.failedBody')).toBeDefined()
    expect(screen.queryByText('platformEmail.test.sentTitle')).toBeNull()
  })

  it('refuses to send when the integration is not configured', () => {
    renderDialog(null)
    expect(
      screen.getByText('platformEmail.test.requiresConfigured'),
    ).toBeDefined()
    const input = screen.getByLabelText(
      /platformEmail.test.recipient/,
    ) as HTMLInputElement
    expect(input.disabled).toBe(true)
    const send = screen.getByText('platformEmail.test.send').closest('button')
    expect(send?.disabled).toBe(true)
  })

  it('shows the standard dialog error on API failure', async () => {
    mocked(sendPlatformEmailTest).mockRejectedValue({
      response: { status: 403, data: { detail: 'Permission denied' } },
    })
    renderDialog()
    fireEvent.change(screen.getByLabelText(/platformEmail.test.recipient/), {
      target: { value: 'ops@example.test' },
    })
    fireEvent.click(screen.getByText('platformEmail.test.send'))
    await waitFor(() => expect(screen.getByText('Permission denied')).toBeDefined())
  })
})
