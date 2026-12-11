/**
 * PlatformDeliveryRecordTable — metadata-only attempt evidence.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

vi.mock('../api/platformEmailApi', async () => {
  const actual = await vi.importActual<typeof import('../api/platformEmailApi')>(
    '../api/platformEmailApi',
  )
  return { ...actual, listPlatformEmailDeliveries: vi.fn() }
})

import { PlatformDeliveryRecordTable } from '../components/platform/PlatformDeliveryRecordTable'
import { listPlatformEmailDeliveries } from '../api/platformEmailApi'

const mocked = vi.mocked

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function renderTable(configured: boolean) {
  return render(<PlatformDeliveryRecordTable configured={configured} />, {
    wrapper,
  })
}

describe('PlatformDeliveryRecordTable', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocked(listPlatformEmailDeliveries).mockResolvedValue({
      items: [],
      limit: 25,
      offset: 0,
    })
  })

  it('renders consumer, recipient, outcome, time and failure reason', async () => {
    mocked(listPlatformEmailDeliveries).mockResolvedValue({
      limit: 25,
      offset: 0,
      items: [
        {
          id: 'd-1',
          consumer: 'registration_verification',
          recipient_address: 'user@example.test',
          sender_address: 'platform@example.test',
          status: 'delivered',
          error: null,
          platform_user_id: null,
          correlation_id: null,
          created_at: '2026-01-02T10:00:00Z',
          delivered_at: '2026-01-02T10:00:01Z',
        },
        {
          id: 'd-2',
          consumer: 'test_send',
          recipient_address: 'ops@example.test',
          sender_address: 'platform@example.test',
          status: 'failed',
          error: '550 mailbox unavailable',
          platform_user_id: null,
          correlation_id: null,
          created_at: '2026-01-01T10:00:00Z',
          delivered_at: null,
        },
      ],
    })
    renderTable(true)
    await waitFor(() =>
      expect(
        screen.getByText('platformEmail.consumers.registration_verification'),
      ).toBeDefined(),
    )
    expect(screen.getByText('user@example.test')).toBeDefined()
    expect(screen.getByText('ops@example.test')).toBeDefined()
    expect(screen.getByText('platformEmail.consumers.test_send')).toBeDefined()
    expect(screen.getByText('platformEmail.deliveryStatuses.delivered')).toBeDefined()
    expect(screen.getByText('platformEmail.deliveryStatuses.failed')).toBeDefined()
    expect(screen.getByText('550 mailbox unavailable')).toBeDefined()
    expect(mocked(listPlatformEmailDeliveries).mock.calls[0][0]).toMatchObject({
      limit: 25,
      offset: 0,
    })
  })

  it('distinguishes no attempts from not configured', async () => {
    renderTable(true)
    await waitFor(() =>
      expect(
        screen.getByText('platformEmail.deliveries.emptyConfigured'),
      ).toBeDefined(),
    )
  })

  it('shows the not-configured empty state', async () => {
    renderTable(false)
    await waitFor(() =>
      expect(
        screen.getByText('platformEmail.deliveries.emptyNotConfigured'),
      ).toBeDefined(),
    )
  })

  it('shows the load error without claiming any send', async () => {
    mocked(listPlatformEmailDeliveries).mockRejectedValue(new Error('boom'))
    renderTable(true)
    await waitFor(() =>
      expect(
        screen.getByText('platformEmail.deliveries.loadError'),
      ).toBeDefined(),
    )
    expect(screen.queryByText('platformEmail.deliveryStatuses.delivered')).toBeNull()
  })
})
