/**
 * PasswordMailDeliveryNotice — honest rendering of the lifecycle mail outcome.
 *
 * The component must never upgrade an outcome: `unavailable`/`failed` render an
 * error, `unconfirmed` a warning, `sent` a success, and a missing delivery
 * renders nothing.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

import { PasswordMailDeliveryNotice } from '../components/auth/PasswordMailDeliveryNotice'

describe('PasswordMailDeliveryNotice', () => {
  it('renders nothing when there is no delivery outcome', () => {
    const { container } = render(<PasswordMailDeliveryNotice delivery={null} />)
    expect(container.firstChild).toBeNull()
  })

  it.each([
    ['sent', 'success'],
    ['unconfirmed', 'warning'],
    ['unavailable', 'error'],
    ['failed', 'error'],
    ['not_attempted', 'info'],
  ] as const)('renders %s with the %s severity', (outcome, severity) => {
    render(
      <PasswordMailDeliveryNotice
        delivery={{ outcome, detail: null, delivery_id: null }}
      />,
    )
    const alert = screen.getByTestId('password-mail-delivery')
    expect(alert.getAttribute('data-outcome')).toBe(outcome)
    const cap = severity.charAt(0).toUpperCase() + severity.slice(1)
    expect(alert.className).toContain(`MuiAlert-standard${cap}`)
    expect(screen.getByText(`passwordReset.delivery.${outcome}.title`)).toBeDefined()
  })

  it('honours a custom test id', () => {
    render(
      <PasswordMailDeliveryNotice
        delivery={{ outcome: 'sent', detail: null, delivery_id: 'd-1' }}
        testId="change-mail-delivery"
      />,
    )
    expect(screen.getByTestId('change-mail-delivery')).toBeDefined()
  })
})
