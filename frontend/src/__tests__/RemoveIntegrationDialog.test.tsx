/**
 * RemoveIntegrationDialog — explicit disable vs remove.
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
  return {
    ...actual,
    removePlatformEmailIntegration: vi.fn(),
    savePlatformEmailIntegration: vi.fn(),
  }
})

import { RemoveIntegrationDialog } from '../components/platform/RemoveIntegrationDialog'
import {
  removePlatformEmailIntegration,
  savePlatformEmailIntegration,
} from '../api/platformEmailApi'

const mocked = vi.mocked
const onClose = vi.fn()

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function renderDialog(mode: 'disable' | 'remove') {
  return render(<RemoveIntegrationDialog open mode={mode} onClose={onClose} />, {
    wrapper,
  })
}

describe('RemoveIntegrationDialog', () => {
  beforeEach(() => vi.clearAllMocks())

  it('remove requires the acknowledgement before it can be confirmed', async () => {
    mocked(removePlatformEmailIntegration).mockResolvedValue({} as never)
    renderDialog('remove')
    const confirm = screen
      .getByText('platformEmail.destructive.removeConfirm')
      .closest('button') as HTMLButtonElement
    expect(confirm.disabled).toBe(true)

    fireEvent.click(screen.getByRole('checkbox'))
    expect(confirm.disabled).toBe(false)
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(mocked(removePlatformEmailIntegration)).toHaveBeenCalledTimes(1),
    )
    expect(onClose).toHaveBeenCalled()
  })

  it('remove never opens without the acknowledgement and fires nothing on cancel', () => {
    renderDialog('remove')
    expect(mocked(removePlatformEmailIntegration)).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('app.cancel'))
    expect(onClose).toHaveBeenCalled()
    expect(mocked(removePlatformEmailIntegration)).not.toHaveBeenCalled()
  })

  it('disable keeps configuration and calls the enabled=false save', async () => {
    mocked(savePlatformEmailIntegration).mockResolvedValue({} as never)
    renderDialog('disable')
    expect(
      screen.getByText('platformEmail.destructive.disableWarningTitle'),
    ).toBeDefined()
    const confirm = screen
      .getByText('platformEmail.destructive.disableConfirm')
      .closest('button') as HTMLButtonElement
    expect(confirm.disabled).toBe(false)
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(mocked(savePlatformEmailIntegration)).toHaveBeenCalledWith({
        enabled: false,
      }),
    )
    expect(mocked(removePlatformEmailIntegration)).not.toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('shows the standard dialog error on permission denial', async () => {
    mocked(removePlatformEmailIntegration).mockRejectedValue({
      response: { status: 403, data: { detail: 'Permission denied' } },
    })
    renderDialog('remove')
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByText('platformEmail.destructive.removeConfirm'))
    await waitFor(() => expect(screen.getByText('Permission denied')).toBeDefined())
    expect(onClose).not.toHaveBeenCalled()
  })
})
