/**
 * PlatformEmailAvailabilityNotice — one deployment-level message, no address.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

import { PlatformEmailAvailabilityNotice } from '../components/email/PlatformEmailAvailabilityNotice'

describe('PlatformEmailAvailabilityNotice', () => {
  it('renders the closed not-configured message', () => {
    render(<PlatformEmailAvailabilityNotice availability="not_configured" />)
    expect(
      screen.getByText('platformEmail.availability.notice.not_configured.title'),
    ).toBeDefined()
    expect(
      screen.getByText('platformEmail.availability.notice.not_configured.body'),
    ).toBeDefined()
    // No address input: the copy can never vary per visitor.
    expect(document.querySelector('input')).toBeNull()
  })

  it('renders the failing message with the provider reason', () => {
    render(
      <PlatformEmailAvailabilityNotice
        availability="failing"
        failureReason="550 mailbox unavailable"
      />,
    )
    expect(
      screen.getByText('platformEmail.availability.notice.failing.title'),
    ).toBeDefined()
    expect(
      screen.getByText('platformEmail.availability.notice.failureReason'),
    ).toBeDefined()
  })

  it('adds the registration-closed line only for the registration context', () => {
    const { rerender } = render(
      <PlatformEmailAvailabilityNotice availability="not_configured" context="registration" />,
    )
    expect(
      screen.getByText('platformEmail.availability.notice.registrationClosed'),
    ).toBeDefined()
    rerender(<PlatformEmailAvailabilityNotice availability="not_configured" />)
    expect(
      screen.queryByText('platformEmail.availability.notice.registrationClosed'),
    ).toBeNull()
  })

  it('hides healthy states by default and can show them explicitly', () => {
    const { rerender } = render(
      <PlatformEmailAvailabilityNotice availability="working" />,
    )
    expect(
      screen.queryByText('platformEmail.availability.notice.working.title'),
    ).toBeNull()
    rerender(<PlatformEmailAvailabilityNotice availability="working" showHealthy />)
    expect(
      screen.getByText('platformEmail.availability.notice.working.title'),
    ).toBeDefined()
  })

  it('renders identical copy for the same deployment state', () => {
    const { container: first } = render(
      <PlatformEmailAvailabilityNotice availability="failing" context="generic" />,
    )
    const firstText = first.textContent
    const { container: second } = render(
      <PlatformEmailAvailabilityNotice availability="failing" context="verification" />,
    )
    expect(second.textContent).toBe(firstText)
  })
})
