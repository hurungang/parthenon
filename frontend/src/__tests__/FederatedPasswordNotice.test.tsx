/**
 * FederatedPasswordNotice — provider-owned credentials notice.
 *
 * Names the provider when known (falls back otherwise), explains nothing can be
 * changed in Parthenon, gives the steps, and offers the provider action only
 * when a handler is supplied.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string, opts?: Record<string, unknown>) =>
    opts && 'provider' in opts ? `${k}:${String(opts.provider)}` : k }),
}))

import { FederatedPasswordNotice } from '../components/auth/FederatedPasswordNotice'

describe('FederatedPasswordNotice', () => {
  it('renders the provider-directed message with the provider name', () => {
    render(<FederatedPasswordNotice mode="request" providerName="Okta" />)
    expect(screen.getByTestId('federated-password-notice')).toBeDefined()
    expect(screen.getByText('passwordReset.federated.title')).toBeDefined()
    // The mode-specific body receives the provider name.
    expect(
      screen.getByText('passwordReset.federated.requestBody:Okta'),
    ).toBeDefined()
  })

  it('uses the provider fallback when none is known', () => {
    render(<FederatedPasswordNotice mode="reset" providerName={null} />)
    // The fallback name is interpolated into the body copy.
    expect(
      screen.getByText(/passwordReset\.federated\.resetBody:passwordReset\.federated\.providerFallback/),
    ).toBeDefined()
  })

  it('offers the provider action only when a handler is supplied', () => {
    const onGoToProvider = vi.fn()
    render(
      <FederatedPasswordNotice
        mode="change"
        providerName="Entra"
        onGoToProvider={onGoToProvider}
      />,
    )
    fireEvent.click(screen.getByTestId('federated-go-to-provider'))
    expect(onGoToProvider).toHaveBeenCalledTimes(1)
  })

  it('omits the provider action when no handler is supplied', () => {
    render(<FederatedPasswordNotice mode="reset" />)
    expect(screen.queryByTestId('federated-go-to-provider')).toBeNull()
  })
})
