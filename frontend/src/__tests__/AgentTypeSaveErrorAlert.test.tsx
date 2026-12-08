/**
 * AgentTypeSaveErrorAlert — save-time refusal renderer for agent-type writes
 * (builtin-agent-identities, Phase 7.2).
 *
 * - `credential_requirement_failed` (422) → banner naming the server, the
 *   per-identity requirement, affected tools and the remedies.
 * - `identity_deprovisioned` (422) → retired identity refusal.
 * - anything else → shared quota / permission alert (standard dialog handling).
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, opts?: Record<string, unknown>) =>
      opts ? `${k} ${Object.values(opts).join(' / ')}` : k,
  }),
}))

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => mockNavigate }
})

import AgentTypeSaveErrorAlert from '../components/agents/AgentTypeSaveErrorAlert'

function credentialError() {
  return Object.assign(new Error('conflict'), {
    isAxiosError: true,
    response: {
      status: 422,
      data: {
        detail: {
          error: 'credential_requirement_failed',
          message: 'bound server requires per-identity credentials',
          identity_id: 'id-b',
          provider_route: '/system/identity-providers',
          errors: [
            {
              resource_id: 'srv-1',
              server_id: 'srv-1',
              server_name: 'oauth-server',
              requirement: 'per_identity',
              tools: ['oauth-server____search'],
              message: 'oauth-server requires per-identity credentials',
            },
          ],
        },
      },
    },
  })
}

function renderAlert(error: unknown) {
  return render(
    <MemoryRouter>
      <AgentTypeSaveErrorAlert error={error} fallbackMessage="app.error" />
    </MemoryRouter>,
  )
}

describe('AgentTypeSaveErrorAlert', () => {
  it('renders the credential-requirement banner naming the server and tools', () => {
    renderAlert(credentialError())
    const banner = screen.getByTestId('credential-requirement-failure')
    expect(banner.textContent).toContain('agents.types.saveRefusalTitle')
    expect(banner.textContent).toContain('oauth-server')
    expect(banner.textContent).toContain('agents.types.credentialRequirementPerIdentity')
    expect(banner.textContent).toContain('oauth-server____search')
    // Remedies present.
    expect(banner.textContent).toContain('agents.types.saveRefusalRemedy')
  })

  it('routes to identity-provider config from the banner', () => {
    renderAlert(credentialError())
    fireEvent.click(screen.getByText('agents.identities.connectProvider'))
    expect(mockNavigate).toHaveBeenCalledWith('/system/identity-providers')
  })

  it('renders the deprovisioned-identity refusal', () => {
    renderAlert(
      Object.assign(new Error('retired'), {
        isAxiosError: true,
        response: {
          status: 422,
          data: {
            detail: {
              error: 'identity_deprovisioned',
              message: "'Eval Agent' is deprovisioned",
              identity_id: 'id-b',
            },
          },
        },
      }),
    )
    expect(screen.getByTestId('identity-deprovisioned-failure')).toBeDefined()
    expect(screen.getByText('agents.types.deprovisionedRefusalTitle')).toBeDefined()
  })

  it('falls through to the quota alert for a quota refusal', () => {
    renderAlert(
      Object.assign(new Error('quota'), {
        isAxiosError: true,
        response: {
          status: 403,
          data: {
            detail: {
              code: 'quota_exhausted',
              quota_type: 'builtin_agent_identities',
              tier: 'free',
              limit: 5,
              used: 5,
              upgrade_path: 'Upgrade or connect a provider',
            },
          },
        },
      }),
    )
    expect(screen.getByTestId('quota-blocked-alert')).toBeDefined()
  })
})
