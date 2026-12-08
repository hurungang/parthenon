/**
 * Retire + delete confirmation dialogs for agent identities
 * (builtin-agent-identities, Phase 6.5).
 *
 * - Retire: explains Active → Suspended → Deprovisioned, history retention,
 *   re-point requirement; calls the retire endpoint and keeps the row.
 * - Delete (unreferenced): frees a built-in quota slot, name reusable.
 * - Delete (referenced): blocked, lists the agent type(s) and offers a route
 *   to open them; the structured 409 detail is parsed for a race.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'
import type { AgentIdentity } from '../types'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

const retireAgentIdentity = vi.fn()
const deleteAgentIdentity = vi.fn()
const listAgentTypesForIdentity = vi.fn()

vi.mock('../api/agentIdentityApi', async () => {
  const actual = await vi.importActual<typeof import('../api/agentIdentityApi')>(
    '../api/agentIdentityApi',
  )
  return {
    ...actual,
    retireAgentIdentity: (...a: unknown[]) => retireAgentIdentity(...a),
    deleteAgentIdentity: (...a: unknown[]) => deleteAgentIdentity(...a),
    listAgentTypesForIdentity: (...a: unknown[]) => listAgentTypesForIdentity(...a),
  }
})

const BUILTIN: AgentIdentity = {
  id: 'builtin-1',
  name: 'Eval Agent',
  identity_kind: 'built_in',
  identity_type: 'realm_user',
  realm_name: null,
  realm_username: null,
  status: 'active',
  token_expires_at: null,
  has_refresh_token: false,
  refresh_token_expires_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

describe('AgentIdentityRetireDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('explains the Active → Suspended → Deprovisioned lifecycle + history retention', async () => {
    const { AgentIdentityRetireDialog } = await import(
      '../components/agents/AgentIdentityRetireDialog'
    )
    render(
      <AgentIdentityRetireDialog open identity={BUILTIN} onClose={vi.fn()} />,
      { wrapper },
    )
    expect(screen.getByText('agents.identities.retireTitle')).toBeDefined()
    expect(screen.getByText('agents.identities.retireLifecycleActive')).toBeDefined()
    expect(screen.getByText('agents.identities.retireLifecycleSuspended')).toBeDefined()
    expect(screen.getByText('agents.identities.retireLifecycleDeprovisioned')).toBeDefined()
    expect(screen.getByText('agents.identities.retireHistoryTitle')).toBeDefined()
  })

  it('calls retire and closes on confirm', async () => {
    retireAgentIdentity.mockResolvedValue({ ...BUILTIN, status: 'deprovisioned' })
    const onClose = vi.fn()
    const onSaved = vi.fn().mockResolvedValue(undefined)
    const { AgentIdentityRetireDialog } = await import(
      '../components/agents/AgentIdentityRetireDialog'
    )
    render(
      <AgentIdentityRetireDialog
        open
        identity={BUILTIN}
        onClose={onClose}
        onSaved={onSaved}
      />,
      { wrapper },
    )
    fireEvent.click(screen.getByText('agents.identities.retireConfirm'))
    await waitFor(() => {
      expect(retireAgentIdentity).toHaveBeenCalledWith('builtin-1')
      expect(onSaved).toHaveBeenCalled()
      expect(onClose).toHaveBeenCalled()
    })
  })
})

describe('AgentIdentityDeleteDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows the unreferenced built-in copy and deletes on confirm', async () => {
    listAgentTypesForIdentity.mockResolvedValue([])
    deleteAgentIdentity.mockResolvedValue(undefined)
    const onSaved = vi.fn()
    const { AgentIdentityDeleteDialog } = await import(
      '../components/agents/AgentIdentityDeleteDialog'
    )
    render(
      <AgentIdentityDeleteDialog
        open
        identity={BUILTIN}
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByText('agents.identities.deleteConfirm')).toBeDefined()
    })
    fireEvent.click(screen.getByRole('button', { name: 'app.delete' }))
    await waitFor(() => {
      expect(deleteAgentIdentity).toHaveBeenCalledWith('builtin-1')
      expect(onSaved).toHaveBeenCalled()
    })
  })

  it('blocks delete when an agent type references the identity, with an open route', async () => {
    listAgentTypesForIdentity.mockResolvedValue([
      { id: 'at-1', name: 'Linked Agent' },
    ])
    const onOpenAgentType = vi.fn()
    const { AgentIdentityDeleteDialog } = await import(
      '../components/agents/AgentIdentityDeleteDialog'
    )
    render(
      <AgentIdentityDeleteDialog
        open
        identity={BUILTIN}
        onClose={vi.fn()}
        onOpenAgentType={onOpenAgentType}
      />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByText('Linked Agent')).toBeDefined()
    })
    // The delete action is disabled while blocked.
    const deleteBtn = screen.getByRole('button', { name: 'app.delete' }) as HTMLButtonElement
    expect(deleteBtn.disabled).toBe(true)
    // Opening the offending agent type routes away.
    fireEvent.click(screen.getByText('agents.identities.openAgentType'))
    expect(onOpenAgentType).toHaveBeenCalledWith('at-1')
  })

  it('parses a 409 conflict detail on a delete race and lists the blocker', async () => {
    listAgentTypesForIdentity.mockResolvedValue([])
    deleteAgentIdentity.mockRejectedValue(
      Object.assign(new Error('conflict'), {
        isAxiosError: true,
        response: {
          status: 409,
          data: {
            detail:
              'agent_type_id:race-at-1|agent_type_name:Race Agent|Built-in identity still referenced.',
          },
        },
      }),
    )
    const { AgentIdentityDeleteDialog } = await import(
      '../components/agents/AgentIdentityDeleteDialog'
    )
    render(
      <AgentIdentityDeleteDialog open identity={BUILTIN} onClose={vi.fn()} />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByText('agents.identities.deleteConfirm')).toBeDefined()
    })
    fireEvent.click(screen.getByRole('button', { name: 'app.delete' }))
    await waitFor(() => {
      expect(screen.getByText(/Race Agent/)).toBeDefined()
    })
  })
})
