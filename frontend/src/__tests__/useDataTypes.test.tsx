import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const apiClientMock = vi.hoisted(() => ({
  get: vi.fn().mockResolvedValue({ data: { items: [], total: 0, page: 1, page_size: 25 } }),
  post: vi.fn().mockResolvedValue({ data: { id: 'new-dt', name: 'New Type' } }),
  put: vi.fn().mockResolvedValue({ data: { id: 'dt-1', name: 'Updated' } }),
  delete: vi.fn().mockResolvedValue({ data: {} }),
}))

vi.mock('../api/apiClient', () => ({ default: apiClientMock }))

import { useCreateDataType, useUpdateDataType, useDeleteDataType, useValidateDataTypeSource } from '../hooks/useDataTypes'

/** Minimal probe exposing the mutation triggers. */
function Probe({ action }: { action: (qc: QueryClient) => Promise<unknown> }) {
  const create = useCreateDataType()
  const update = useUpdateDataType()
  const del = useDeleteDataType()
  const validate = useValidateDataTypeSource()
  return (
    <QueryClientContext.Consumer>
      {(qcOrNull) => {
        const qc = qcOrNull as QueryClient
        return (
        <div>
          <button
            data-testid="run"
            onClick={() => {
              void action(qc)
            }}
          />
          <button
            data-testid="validate"
            onClick={() => {
              void validate.mutateAsync({ schema: { type: 'object' } })
            }}
          />
          <button data-testid="create" onClick={() => void create.mutateAsync({ name: 'x', slug: 'x' })} />
          <button data-testid="update" onClick={() => void update.mutateAsync({ id: 'dt-1', payload: { name: 'y' } })} />
          <button data-testid="delete" onClick={() => void del.mutateAsync('dt-1')} />
          <span>{create.isPending ? 'pending' : 'idle'}</span>
        </div>
        )
      }}
    </QueryClientContext.Consumer>
  )
}

const QueryClientContext = React.createContext<QueryClient | null>(null)

describe('useDataTypes invalidation', () => {
  let qc: QueryClient
  let invalidateSpy: ReturnType<typeof vi.fn>

  beforeEach(() => {
    vi.clearAllMocks()
    qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    invalidateSpy = vi.fn()
    qc.invalidateQueries = invalidateSpy as unknown as QueryClient['invalidateQueries']
  })

  function renderProbe(action: (qc: QueryClient) => Promise<unknown>) {
    return render(
      <QueryClientContext.Provider value={qc}>
        <QueryClientProvider client={qc}>
          <Probe action={action} />
        </QueryClientProvider>
      </QueryClientContext.Provider>,
    )
  }

  const CONSUMER_KEYS = [
    ['data-types'],
    ['agents', 'types'],
    ['decision-tools'],
  ]

  it.each([
    ['create', 'create', 'post'],
    ['update', 'update', 'put'],
    ['delete', 'delete', 'delete'],
  ])('%s mutation invalidates data types, agent types and decision tools', async (_name, trigger, method) => {
    renderProbe(async () => undefined)
    fireEvent.click(screen.getByTestId(trigger))
    await waitFor(() => {
      expect(apiClientMock[method as 'post' | 'put' | 'delete']).toHaveBeenCalled()
    })
    await waitFor(() => {
      const keys = invalidateSpy.mock.calls.map((call) => (call[0] as { queryKey?: unknown[] })?.queryKey)
      for (const expected of CONSUMER_KEYS) {
        expect(keys.some((k) => JSON.stringify(k) === JSON.stringify(expected))).toBe(true)
      }
    })
  })

  it('validate-source does not invalidate anything (validate-only route)', async () => {
    apiClientMock.post.mockResolvedValueOnce({
      data: { valid: true, is_guided_representable: true, schema: null, fields: [], problems: [] },
    })
    renderProbe(async () => undefined)
    fireEvent.click(screen.getByTestId('validate'))
    await waitFor(() => {
      expect(apiClientMock.post).toHaveBeenCalledWith('/data-types/validate-source', {
        schema: { type: 'object' },
      })
    })
    expect(invalidateSpy).not.toHaveBeenCalled()
  })
})
