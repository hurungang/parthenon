/**
 * AssignRolesToIdentityDialog — shared role-assignment flow for both identity
 * kinds (builtin-agent-identities). The dialog is unchanged by the identity
 * kind; this proves it works identically for a built-in identity (parity).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'
import type { AgentIdentity } from '../types'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, opts?: Record<string, unknown>) =>
      opts ? `${k} ${Object.values(opts).join(' / ')}` : k,
  }),
}))

const mockGet = vi.fn()
const mockPost = vi.fn()
const mockDelete = vi.fn()

vi.mock('../api/apiClient', () => ({
  default: {
    get: (...a: unknown[]) => mockGet(...a),
    post: (...a: unknown[]) => mockPost(...a),
    delete: (...a: unknown[]) => mockDelete(...a),
  },
}))

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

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

const ROLES = [
  { id: 'role-1', name: 'Analyst Role', description: 'Reads data', sop_ids: [], skill_ids: [], allowed_identity_types: [], created_at: '', updated_at: '' },
  { id: 'role-2', name: 'Writer Role', description: null, sop_ids: [], skill_ids: [], allowed_identity_types: [], created_at: '', updated_at: '' },
]

describe('AssignRolesToIdentityDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGet.mockImplementation((url: string) => {
      if (url === '/agents/roles') return Promise.resolve({ data: ROLES })
      if (url === '/agents/identities/builtin-1/roles') return Promise.resolve({ data: [] })
      return Promise.resolve({ data: [] })
    })
    mockPost.mockResolvedValue({ data: {} })
  })

  it('lists all roles and posts the newly-selected ids for a built-in identity', async () => {
    const { AssignRolesToIdentityDialog } = await import(
      '../pages/agents/AssignRolesToIdentityDialog'
    )
    const onSaved = vi.fn().mockResolvedValue(undefined)
    render(
      <AssignRolesToIdentityDialog
        open
        identity={BUILTIN}
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
      { wrapper },
    )

    await waitFor(() => {
      expect(screen.getByText('Analyst Role')).toBeDefined()
      expect(screen.getByText('Writer Role')).toBeDefined()
    })

    // Select both roles then save.
    fireEvent.click(screen.getByText('Analyst Role'))
    fireEvent.click(screen.getByText('Writer Role'))
    fireEvent.click(screen.getByRole('button', { name: 'app.save' }))

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith('/agents/identities/builtin-1/roles', {
        role_ids: ['role-1', 'role-2'],
      })
      expect(onSaved).toHaveBeenCalled()
    })
  })

  it('pre-selects roles already assigned to the identity', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url === '/agents/roles') return Promise.resolve({ data: ROLES })
      if (url === '/agents/identities/builtin-1/roles')
        return Promise.resolve({ data: [ROLES[0]] })
      return Promise.resolve({ data: [] })
    })

    const { AssignRolesToIdentityDialog } = await import(
      '../pages/agents/AssignRolesToIdentityDialog'
    )
    render(
      <AssignRolesToIdentityDialog
        open
        identity={BUILTIN}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
      { wrapper },
    )

    await waitFor(() => {
      const checkboxes = screen.getAllByRole('checkbox') as HTMLInputElement[]
      expect(checkboxes[0].checked).toBe(true)
      expect(checkboxes[1].checked).toBe(false)
    })
  })
})
