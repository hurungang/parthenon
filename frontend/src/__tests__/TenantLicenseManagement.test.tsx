/**
 * TenantLicenseManagement — platform console license assignment
 * (Phase 10.18, CS-33/CS-34/CS-43 UI side).
 *
 * - Tier + usage columns render from the extended tenant list response
 *   (free defaults when unlicensed; aggregate counts only)
 * - License dialog: tier select pre-fills editable per-tier preset
 *   limits; assign vs change button states; invalid input (non-positive
 *   limits) disables saving
 * - Assign/change/remove refresh the parent table WITHOUT a page reload
 *   (TanStack Query invalidation), with an explicit free-fallback
 *   confirmation step before removal
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  // Interpolation-aware: values are appended so numeric usage summaries
  // are assertable.
  useTranslation: () => ({
    t: (k: string, opts?: Record<string, unknown>) =>
      opts ? `${k} ${Object.values(opts).join(' / ')}` : k,
  }),
}))

import {
  listTenants,
  assignTenantLicense,
  removeTenantLicense,
  createTenant,
  getLicenseTierDefaults,
  updateLicenseTierDefault,
  type Tenant,
} from '../api/platformAdminApi'

vi.mock('../api/platformAdminApi', () => ({
  listTenants: vi.fn(),
  assignTenantLicense: vi.fn(),
  removeTenantLicense: vi.fn(),
  createTenant: vi.fn(),
  updateTenant: vi.fn(),
  suspendTenant: vi.fn(),
  resumeTenant: vi.fn(),
  deleteTenant: vi.fn(),
  getLicenseTierDefaults: vi.fn(),
  updateLicenseTierDefault: vi.fn(),
}))

import { TenantManagementPage } from '../pages/platform/TenantManagementPage'

const mocked = vi.mocked

/** Plan defaults served by the mocked API (free/team/enterprise). */
const tierDefaults = [
  {
    tier: 'free' as const,
    max_users: 10,
    max_agent_types: 5,
    monthly_agent_executions: 100,
    max_builtin_agent_identities: 5,
  },
  {
    tier: 'team' as const,
    max_users: 25,
    max_agent_types: 15,
    monthly_agent_executions: 1000,
    max_builtin_agent_identities: 25,
  },
  {
    tier: 'enterprise' as const,
    max_users: 100,
    max_agent_types: 50,
    monthly_agent_executions: 10000,
    max_builtin_agent_identities: 50,
  },
]

const usageFree = {
  tier: 'free' as const,
  max_users: 10,
  max_agent_types: 5,
  monthly_agent_executions: 100,
  max_builtin_agent_identities: 5,
  users: 1,
  agent_types: 0,
  executions_this_month: 3,
  builtin_agent_identities: 0,
}

const usageTeam = {
  tier: 'team' as const,
  max_users: 25,
  max_agent_types: 15,
  monthly_agent_executions: 1000,
  max_builtin_agent_identities: 25,
  users: 7,
  agent_types: 4,
  executions_this_month: 250,
  builtin_agent_identities: 3,
}

const unlicensed: Tenant = {
  id: '11111111-1111-1111-1111-111111111111',
  name: 'Acme Corp',
  slug: 'acme',
  status: 'active',
  is_system_tenant: false,
  is_onboarded: true,
  admin_contact_name: 'Ada',
  admin_contact_email: 'ada@acme.test',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  license: null,
  usage: usageFree,
}

const licensed: Tenant = {
  ...unlicensed,
  id: '22222222-2222-2222-2222-222222222222',
  name: 'Globex',
  slug: 'globex',
  license: {
    tier: 'team',
    max_users: 25,
    max_agent_types: 15,
    monthly_agent_executions: 1000,
    assigned_at: '2026-02-01T00:00:00Z',
  },
  usage: usageTeam,
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const result = render(
    <QueryClientProvider client={qc}>
      <TenantManagementPage />
    </QueryClientProvider>,
  )
  return { ...result, qc }
}

/** Wait until the plan-defaults query has resolved (presets come from it). */
async function waitForDefaults(qc: QueryClient) {
  await waitFor(() => {
    expect(qc.getQueryData(['platform', 'license-tier-defaults'])).toBeDefined()
  })
}

/** MUI TextField test id sits on the wrapper; the real input is inside. */
function inputWithin(testId: string): HTMLInputElement {
  return screen.getByTestId(testId).querySelector('input') as HTMLInputElement
}

describe('TenantLicenseManagement (platform console)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocked(listTenants).mockResolvedValue({
      items: [unlicensed, licensed],
      total: 2,
    })
    mocked(assignTenantLicense).mockResolvedValue({
      tier: 'team',
      max_users: 25,
      max_agent_types: 15,
      monthly_agent_executions: 1000,
      assigned_at: '2026-02-01T00:00:00Z',
    })
    mocked(removeTenantLicense).mockResolvedValue(undefined)
    mocked(getLicenseTierDefaults).mockResolvedValue({ items: tierDefaults })
    mocked(updateLicenseTierDefault).mockImplementation(async (tier, body) => ({
      tier,
      ...body,
    }))
  })

  it('renders tier and usage columns with free defaults when unlicensed', async () => {
    renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))

    // Tier chips.
    expect(screen.getByTestId('tenant-tier-acme').textContent).toBe(
      'platform.tenants.tierValue.free',
    )
    expect(screen.getByTestId('tenant-tier-globex').textContent).toBe(
      'platform.tenants.tierValue.team',
    )
    // Usage summaries show used vs limit aggregates only.
    expect(screen.getByTestId('tenant-usage-acme').textContent).toContain('1')
    expect(screen.getByTestId('tenant-usage-acme').textContent).toContain('10')
    expect(screen.getByTestId('tenant-usage-globex').textContent).toContain(
      '250',
    )
  })

  it('assigns a license via the dialog and refreshes the table without reload', async () => {
    const renderResult = renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))
    await waitForDefaults(renderResult.qc)
    const urlBefore = renderResult.baseElement.ownerDocument.location.href

    // Open the license dialog for the unlicensed tenant.
    fireEvent.click(screen.getByTestId('license-button-acme'))
    expect(screen.getByTestId('license-dialog')).toBeDefined()

    // Defaults pre-filled with the FREE tier plan defaults.
    expect(inputWithin('license-max-users').value).toBe('10')
    expect(inputWithin('license-max-builtin').value).toBe('5')

    // Pick the team tier — plan defaults pre-fill (editable) limits.
    fireEvent.change(inputWithin('license-tier-select'), { target: { value: 'team' } })
    await waitFor(() => {
      expect(inputWithin('license-max-users').value).toBe('25')
      expect(inputWithin('license-monthly-executions').value).toBe('1000')
      expect(inputWithin('license-max-builtin').value).toBe('25')
    })

    fireEvent.click(screen.getByTestId('license-save-button'))

    await waitFor(() => {
      expect(mocked(assignTenantLicense)).toHaveBeenCalledWith('11111111-1111-1111-1111-111111111111', {
        tier: 'team',
        max_users: 25,
        max_agent_types: 15,
        monthly_agent_executions: 1000,
        max_builtin_agent_identities: 25,
      })
    })
    // Parent table refreshed automatically (invalidateQueries → refetch).
    await waitFor(() => {
      expect(mocked(listTenants).mock.calls.length).toBeGreaterThanOrEqual(2)
    })
    await waitFor(() => {
      expect(screen.queryByTestId('license-dialog')).toBeNull()
    })
    expect(urlBefore).toBe(
      renderResult.baseElement.ownerDocument.location.href,
    )
  })

  it('shows the CHANGE state for a tenant that already has a license', async () => {
    const { qc } = renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-globex'))
    await waitForDefaults(qc)

    fireEvent.click(screen.getByTestId('license-button-globex'))
    // Pre-filled from the ACTIVE license, not the free preset.
    expect(inputWithin('license-max-users').value).toBe('25')
    // Legacy license without a built-in limit falls back to the tier default.
    expect(inputWithin('license-max-builtin').value).toBe('25')
    // Assign button shows the change label when a license exists.
    expect(screen.getByTestId('license-save-button').textContent).toBe(
      'platform.tenants.licenseChange',
    )
    // Remove is offered with an explicit free-fallback confirmation step.
    expect(screen.getByTestId('license-remove-button')).toBeDefined()
  })

  it('removes a license only after the explicit free-fallback confirmation', async () => {
    renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-globex'))

    fireEvent.click(screen.getByTestId('license-button-globex'))
    fireEvent.click(screen.getByTestId('license-remove-button'))

    // Confirmation step: warning + confirm button, no direct removal yet.
    expect(
      screen.getByText('platform.tenants.licenseRemoveWarning', { exact: false }),
    ).toBeDefined()
    expect(mocked(removeTenantLicense)).not.toHaveBeenCalled()

    fireEvent.click(screen.getByTestId('license-remove-confirm'))
    await waitFor(() => {
      expect(mocked(removeTenantLicense)).toHaveBeenCalledWith(
        '22222222-2222-2222-2222-222222222222',
      )
    })
    // Table refreshed without reload; dialog closed.
    await waitFor(() => {
      expect(mocked(listTenants).mock.calls.length).toBeGreaterThanOrEqual(2)
      expect(screen.queryByTestId('license-dialog')).toBeNull()
    })
  })

  it('disables saving when any limit is non-positive (invalid input)', async () => {
    renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))

    fireEvent.click(screen.getByTestId('license-button-acme'))
    const usersInput = screen
      .getByTestId('license-max-users')
      .querySelector('input') as HTMLInputElement

    fireEvent.change(usersInput, { target: { value: '0' } })
    expect(screen.getByTestId('license-save-button')).toHaveProperty(
      'disabled',
      true,
    )

    fireEvent.change(usersInput, { target: { value: '-5' } })
    expect(screen.getByTestId('license-save-button')).toHaveProperty(
      'disabled',
      true,
    )

    fireEvent.change(usersInput, { target: { value: '12' } })
    expect(screen.getByTestId('license-save-button')).toHaveProperty(
      'disabled',
      false,
    )
  })

  it('allows zero built-in identities but rejects negative values', async () => {
    const { qc } = renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))
    await waitForDefaults(qc)

    fireEvent.click(screen.getByTestId('license-button-acme'))
    const builtinInput = inputWithin('license-max-builtin')
    expect(builtinInput.value).toBe('5')

    // Explicit 0 is valid — no built-in agent identities for this tenant.
    fireEvent.change(builtinInput, { target: { value: '0' } })
    expect(screen.getByTestId('license-save-button')).toHaveProperty('disabled', false)

    fireEvent.change(builtinInput, { target: { value: '-1' } })
    expect(screen.getByTestId('license-save-button')).toHaveProperty('disabled', true)

    fireEvent.change(builtinInput, { target: { value: '2' } })
    fireEvent.click(screen.getByTestId('license-save-button'))
    await waitFor(() => {
      expect(mocked(assignTenantLicense)).toHaveBeenCalledWith(
        '11111111-1111-1111-1111-111111111111',
        {
          tier: 'free',
          max_users: 10,
          max_agent_types: 5,
          monthly_agent_executions: 100,
          max_builtin_agent_identities: 2,
        },
      )
    })
  })

  it('edits plan defaults per tier and saves only the changed tiers', async () => {
    const { qc } = renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))
    await waitForDefaults(qc)

    fireEvent.click(screen.getByTestId('plan-defaults-button'))
    expect(screen.getByTestId('plan-defaults-dialog')).toBeDefined()
    expect(screen.getByTestId('plan-defaults-free')).toBeDefined()
    expect(screen.getByTestId('plan-defaults-team')).toBeDefined()
    expect(screen.getByTestId('plan-defaults-enterprise')).toBeDefined()

    // Seeded from the live plan defaults.
    expect(inputWithin('plan-default-team-max-users').value).toBe('25')
    expect(inputWithin('plan-default-team-max-builtin').value).toBe('25')

    fireEvent.change(inputWithin('plan-default-team-max-users'), {
      target: { value: '40' },
    })
    fireEvent.change(inputWithin('plan-default-team-max-builtin'), {
      target: { value: '0' },
    })
    fireEvent.click(screen.getByTestId('plan-defaults-save'))

    await waitFor(() => {
      expect(mocked(updateLicenseTierDefault)).toHaveBeenCalledTimes(1)
      expect(mocked(updateLicenseTierDefault)).toHaveBeenCalledWith('team', {
        max_users: 40,
        max_agent_types: 15,
        monthly_agent_executions: 1000,
        max_builtin_agent_identities: 0,
      })
    })
    // Dialog closes and the tenant/defaults queries are invalidated.
    await waitFor(() => {
      expect(screen.queryByTestId('plan-defaults-dialog')).toBeNull()
      expect(mocked(listTenants).mock.calls.length).toBeGreaterThanOrEqual(2)
    })
  })

  it('disables saving plan defaults on invalid input and when unchanged', async () => {
    const { qc } = renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))
    await waitForDefaults(qc)

    fireEvent.click(screen.getByTestId('plan-defaults-button'))
    // Nothing changed yet → save disabled.
    expect(screen.getByTestId('plan-defaults-save')).toHaveProperty('disabled', true)

    const freeUsers = inputWithin('plan-default-free-max-users')
    fireEvent.change(freeUsers, { target: { value: '0' } })
    expect(screen.getByTestId('plan-defaults-save')).toHaveProperty('disabled', true)

    fireEvent.change(freeUsers, { target: { value: '12' } })
    expect(screen.getByTestId('plan-defaults-save')).toHaveProperty('disabled', false)
  })

  it('surfaces plan-defaults API errors inside the dialog', async () => {
    mocked(updateLicenseTierDefault).mockRejectedValue(
      Object.assign(new Error('denied'), {
        isAxiosError: true,
        response: { status: 403, data: { detail: 'Permission denied' } },
      }),
    )
    const { qc } = renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))
    await waitForDefaults(qc)

    fireEvent.click(screen.getByTestId('plan-defaults-button'))
    fireEvent.change(inputWithin('plan-default-free-max-users'), {
      target: { value: '12' },
    })
    fireEvent.click(screen.getByTestId('plan-defaults-save'))

    await waitFor(() => {
      expect(screen.getByText(/Permission denied/)).toBeDefined()
    })
    expect(screen.getByTestId('plan-defaults-dialog')).toBeDefined()
  })

  it('creates a tenant with the selected license tier (default Free)', async () => {
    mocked(createTenant).mockResolvedValue(unlicensed)
    renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))

    fireEvent.click(screen.getByText('platform.tenants.create'))
    // Tier selector defaults to Free and the seeding note is shown.
    expect(inputWithin('tenant-create-tier').value).toBe('free')
    expect(screen.getByText('platform.tenants.createTierNote')).toBeDefined()

    fireEvent.change(inputWithin('tenant-create-tier'), { target: { value: 'team' } })
    fireEvent.change(screen.getByTestId('tenant-name-input').querySelector('input') as HTMLInputElement, {
      target: { value: 'Initech' },
    })
    fireEvent.change(screen.getByTestId('tenant-slug-input').querySelector('input') as HTMLInputElement, {
      target: { value: 'initech' },
    })
    fireEvent.click(screen.getByText('app.save'))

    await waitFor(() => {
      expect(mocked(createTenant).mock.calls[0][0]).toEqual(
        expect.objectContaining({
          name: 'Initech',
          slug: 'initech',
          license_tier: 'team',
        }),
      )
    })
  })

  it('surfaces license API errors inside the dialog (dialog error standard)', async () => {
    mocked(assignTenantLicense).mockRejectedValue(
      Object.assign(new Error('denied'), {
        isAxiosError: true,
        response: { status: 403, data: { detail: 'Permission denied' } },
      }),
    )
    renderPage()
    await waitFor(() => screen.getByTestId('tenant-row-acme'))

    fireEvent.click(screen.getByTestId('license-button-acme'))
    fireEvent.click(screen.getByTestId('license-save-button'))

    await waitFor(() => {
      expect(screen.getByText(/Permission denied/)).toBeDefined()
    })
    // The dialog stays open so the operator can correct or cancel.
    expect(screen.getByTestId('license-dialog')).toBeDefined()
  })
})
