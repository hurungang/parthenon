/**
 * EmailIntegrationCard — the platform settings card.
 *
 * Asserts the four derived availability states, the configured credential
 * indicator, the action set appropriate to enabled/disabled, and that the card
 * never renders a credential field/value.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

import { EmailIntegrationCard } from '../components/platform/EmailIntegrationCard'
import type { PlatformEmailIntegrationRead } from '../api/platformEmailApi'

const noop = vi.fn()

function integration(
  overrides: Partial<PlatformEmailIntegrationRead> = {},
): PlatformEmailIntegrationRead {
  return {
    configured: true,
    enabled: true,
    provider_family: 'smtp',
    sender_address: 'platform@example.test',
    sender_name: 'Platform Mail',
    settings: {
      smtp_host: 'smtp.test.local',
      smtp_port: '2525',
      smtp_username: 'relay',
      use_tls: 'true',
    },
    secret_configured: { smtp_password: true },
    availability: {
      status: 'working',
      last_success_at: '2026-01-01T12:00:00Z',
      last_failure_at: null,
      last_failure_reason: null,
      last_tested_at: '2026-01-01T12:00:00Z',
    },
    last_tested_at: '2026-01-01T12:00:00Z',
    ...overrides,
  }
}

function renderCard(data: PlatformEmailIntegrationRead | null) {
  return render(
    <EmailIntegrationCard
      integration={data}
      onEdit={noop}
      onTest={noop}
      onDisable={noop}
      onEnable={noop}
      onRemove={noop}
    />,
  )
}

describe('EmailIntegrationCard', () => {
  beforeEach(() => vi.clearAllMocks())

  it('renders the not-configured variant with a configure action', () => {
    renderCard(null)
    expect(screen.getByText('platformEmail.card.notConfiguredTitle')).toBeDefined()
    expect(screen.getByText('platformEmail.card.configure')).toBeDefined()
    // No credential input ever exists on the card.
    expect(document.querySelector('input[type="password"]')).toBeNull()
  })

  it('renders the working state with provider, sender and configured chip', () => {
    renderCard(integration())
    expect(screen.getAllByText('platformEmail.availability.working').length).toBeGreaterThan(0)
    expect(screen.getByText('platformEmail.card.credentialConfigured')).toBeDefined()
    expect(screen.getByText('Platform Mail <platform@example.test>')).toBeDefined()
    expect(screen.getByText('platformEmail.providerFamilies.smtp')).toBeDefined()
    expect(screen.getByText('platformEmail.card.stateWorkingTitle')).toBeDefined()
  })

  it('renders configured-but-unverified without claiming success', () => {
    renderCard(
      integration({
        availability: {
          status: 'configured_unverified',
          last_success_at: null,
          last_failure_at: null,
          last_failure_reason: null,
          last_tested_at: null,
        },
      }),
    )
    expect(
      screen.getAllByText('platformEmail.availability.configured_unverified').length,
    ).toBeGreaterThan(0)
    expect(screen.getByText('platformEmail.card.stateUnprovenTitle')).toBeDefined()
    expect(screen.queryByText('platformEmail.card.stateWorkingTitle')).toBeNull()
  })

  it('renders the failing state with the provider reason', async () => {
    renderCard(
      integration({
        availability: {
          status: 'failing',
          last_success_at: null,
          last_failure_at: '2026-01-01T12:00:00Z',
          last_failure_reason: '550 mailbox unavailable',
          last_tested_at: null,
        },
      }),
    )
    expect(screen.getAllByText('platformEmail.availability.failing').length).toBeGreaterThan(
      0,
    )
    expect(screen.getByText('platformEmail.card.stateFailingTitle')).toBeDefined()
    // The failure detail is available behind the card's `?` help control.
    fireEvent.click(screen.getByTestId('email-integration-help'))
    const help = await screen.findByTestId('email-integration-help-content')
    expect(help.textContent).toContain('platformEmail.card.stateFailingBody')
  })

  it('renders the disabled state with enable/edit/remove actions', () => {
    renderCard(
      integration({
        enabled: false,
        availability: {
          status: 'not_configured',
          last_success_at: '2026-01-01T12:00:00Z',
          last_failure_at: null,
          last_failure_reason: null,
          last_tested_at: null,
        },
      }),
    )
    expect(screen.getByText('platformEmail.card.stateDisabledTitle')).toBeDefined()
    expect(screen.getByText('platformEmail.card.actionEnable')).toBeDefined()
    expect(screen.queryByText('platformEmail.card.actionTestSend')).toBeNull()
    expect(screen.getByText('platformEmail.card.actionRemove')).toBeDefined()
  })

  it('wires the enabled action set to its handlers', () => {
    renderCard(integration())
    fireEvent.click(screen.getByText('platformEmail.card.actionEdit'))
    fireEvent.click(screen.getByText('platformEmail.card.actionTestSend'))
    fireEvent.click(screen.getByText('platformEmail.card.actionDisable'))
    fireEvent.click(screen.getByText('platformEmail.card.actionRemove'))
    expect(noop).toHaveBeenCalledTimes(4)
  })
})
