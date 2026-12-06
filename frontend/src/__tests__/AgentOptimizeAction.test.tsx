import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, params?: Record<string, unknown>) => {
      let out = k
      if (params) {
        for (const [key, value] of Object.entries(params)) {
          out = out.split(`{{${key}}}`).join(String(value))
        }
      }
      return out
    },
  }),
}))

const mockApiGet = vi.fn()
const mockApiPost = vi.fn()

vi.mock('../api/apiClient', () => ({
  default: {
    get: (...args: unknown[]) => mockApiGet(...args),
    post: (...args: unknown[]) => mockApiPost(...args),
  },
}))

import { AgentOptimizeAction } from '../components/agents/AgentOptimizeAction'

/**
 * The one-shot Optimize action reads the same gate as the Optimized Plan tab:
 * while an `optimize-and-verify` run is in flight (possibly started from
 * another surface) the trigger stays disabled instead of allowing a duplicate.
 */

function wrapper({ children }: { children: React.ReactNode }) {
  return (
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
      }
    >
      {children}
    </QueryClientProvider>
  )
}

function mockGate(gate: Record<string, unknown>) {
  mockApiGet.mockResolvedValue({
    data: { can_optimize: true, successful_executions: 3, ...gate },
  })
}

describe('AgentOptimizeAction', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApiPost.mockResolvedValue({ data: { id: 'job-1' } })
  })

  it('disables the action while an optimization run is in flight', async () => {
    mockGate({ optimization_in_flight: true })

    render(<AgentOptimizeAction agentTypeId="at-1" variant="button" />, { wrapper })

    await waitFor(() => {
      expect(
        (screen.getByTestId('optimize-agent-action') as HTMLButtonElement).disabled,
      ).toBe(true)
    })
  })

  it('enables the action when no run is in flight and the gate allows it', async () => {
    mockGate({ optimization_in_flight: false })

    render(<AgentOptimizeAction agentTypeId="at-1" variant="button" />, { wrapper })

    await waitFor(() => {
      expect(
        (screen.getByTestId('optimize-agent-action') as HTMLButtonElement).disabled,
      ).toBe(false)
    })
  })

  it('does not read the gate for deferred list rows (no per-row call storm)', async () => {
    render(<AgentOptimizeAction agentTypeId="at-1" variant="icon" deferGate />, {
      wrapper,
    })

    expect(
      (screen.getByTestId('optimize-agent-action') as HTMLButtonElement).disabled,
    ).toBe(false)
    expect(mockApiGet).not.toHaveBeenCalled()
  })

  it('reads the gate on first hover for deferred list rows', async () => {
    mockGate({ optimization_in_flight: false })

    render(<AgentOptimizeAction agentTypeId="at-1" variant="icon" deferGate />, {
      wrapper,
    })
    expect(mockApiGet).not.toHaveBeenCalled()

    fireEvent.mouseOver(
      screen.getByTestId('optimize-agent-action').closest('span') as HTMLElement,
    )

    await waitFor(() => {
      expect(mockApiGet).toHaveBeenCalledWith(
        '/agents/types/at-1/optimization-gate',
      )
    })
  })
})
