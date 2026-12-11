/**
 * EmailIntegrationDialog — create/edit the singleton integration.
 *
 * Populate non-secret values, blank credential marked configured, preserve on
 * blank, replace without echo, client validation and server field errors.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

vi.mock('../api/platformEmailApi', async () => {
  const actual = await vi.importActual<typeof import('../api/platformEmailApi')>(
    '../api/platformEmailApi',
  )
  return { ...actual, savePlatformEmailIntegration: vi.fn() }
})

import { EmailIntegrationDialog } from '../components/platform/EmailIntegrationDialog'
import { savePlatformEmailIntegration } from '../api/platformEmailApi'
import type { PlatformEmailIntegrationRead } from '../api/platformEmailApi'

const mocked = vi.mocked
const onClose = vi.fn()
const onSaved = vi.fn()

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function configuredIntegration(): PlatformEmailIntegrationRead {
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
  }
}

function renderDialog(integration: PlatformEmailIntegrationRead | null) {
  return render(
    <EmailIntegrationDialog
      open
      integration={integration}
      onClose={onClose}
      onSaved={onSaved}
    />,
    { wrapper },
  )
}

const blankResult = {
  ...configuredIntegration(),
}

describe('EmailIntegrationDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocked(savePlatformEmailIntegration).mockResolvedValue(blankResult)
  })

  it('populates non-secret values and leaves the credential blank + configured', () => {
    renderDialog(configuredIntegration())
    expect(
      (screen.getByLabelText(/platformEmail.edit.senderAddress/) as HTMLInputElement)
        .value,
    ).toBe('platform@example.test')
    expect(
      (screen.getByLabelText(/platformEmail.edit.relayHost/) as HTMLInputElement).value,
    ).toBe('smtp.test.local')
    const credential = screen.getByLabelText(
      /platformEmail.edit.relayPassword/,
    ) as HTMLInputElement
    assertBlankCredential(credential)
    expect(
      screen.getByText('platformEmail.edit.credentialKeepHint'),
    ).toBeDefined()
  })

  it('preserves the stored credential when the field is left blank', async () => {
    renderDialog(configuredIntegration())
    fireEvent.click(screen.getByText('platformEmail.edit.saveChanges'))
    await waitFor(() => expect(mocked(savePlatformEmailIntegration)).toHaveBeenCalled())
    const payload = mocked(savePlatformEmailIntegration).mock.calls[0][0]
    expect(payload.credential).toBeNull()
    expect(payload.provider_family).toBe('smtp')
    expect(payload.settings?.smtp_host).toBe('smtp.test.local')
    expect(onSaved).toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('sends a typed credential for replacement without rendering it back', async () => {
    renderDialog(configuredIntegration())
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.relayPassword/), {
      target: { value: 'new-secret-value' },
    })
    fireEvent.click(screen.getByText('platformEmail.edit.saveChanges'))
    await waitFor(() => expect(mocked(savePlatformEmailIntegration)).toHaveBeenCalled())
    expect(
      mocked(savePlatformEmailIntegration).mock.calls[0][0].credential,
    ).toBe('new-secret-value')
  })

  it('requires a credential on first configuration', () => {
    renderDialog(null)
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.senderAddress/), {
      target: { value: 'platform@example.test' },
    })
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.relayHost/), {
      target: { value: 'smtp.test.local' },
    })
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.relayPort/), {
      target: { value: '2525' },
    })
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.relayUsername/), {
      target: { value: 'relay' },
    })
    fireEvent.click(screen.getByText('platformEmail.edit.save'))
    expect(
      screen.getByText('platformEmail.edit.errors.credentialRequired'),
    ).toBeDefined()
    expect(mocked(savePlatformEmailIntegration)).not.toHaveBeenCalled()
  })

  it('shows client-side field validation for a malformed sender and port', () => {
    renderDialog(null)
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.senderAddress/), {
      target: { value: 'not-an-email' },
    })
    fireEvent.change(screen.getByLabelText(/platformEmail.edit.relayPort/), {
      target: { value: '99999' },
    })
    fireEvent.click(screen.getByText('platformEmail.edit.save'))
    expect(
      screen.getByText('platformEmail.edit.errors.senderAddressInvalid'),
    ).toBeDefined()
    expect(screen.getByText('platformEmail.edit.errors.portRange')).toBeDefined()
    expect(mocked(savePlatformEmailIntegration)).not.toHaveBeenCalled()
  })

  it('renders structured server field errors inline', async () => {
    mocked(savePlatformEmailIntegration).mockRejectedValue({
      response: {
        status: 422,
        data: {
          detail: {
            error: 'invalid_platform_email_configuration',
            fields: { smtp_port: 'The SMTP port must be between 1 and 65535.' },
          },
        },
      },
    })
    renderDialog(configuredIntegration())
    fireEvent.click(screen.getByText('platformEmail.edit.saveChanges'))
    await waitFor(() =>
      expect(
        screen.getByText('The SMTP port must be between 1 and 65535.'),
      ).toBeDefined(),
    )
    expect(onClose).not.toHaveBeenCalled()
  })

  it('shows the standard dialog error on a non-field API failure', async () => {
    mocked(savePlatformEmailIntegration).mockRejectedValue({
      response: { status: 403, data: { detail: 'Permission denied' } },
    })
    renderDialog(configuredIntegration())
    fireEvent.click(screen.getByText('platformEmail.edit.saveChanges'))
    await waitFor(() => expect(screen.getByText('Permission denied')).toBeDefined())
    expect(onClose).not.toHaveBeenCalled()
  })
})

function assertBlankCredential(input: HTMLInputElement) {
  expect(input.value).toBe('')
  expect(input.placeholder).toBe('platformEmail.edit.credentialKeepPlaceholder')
}
