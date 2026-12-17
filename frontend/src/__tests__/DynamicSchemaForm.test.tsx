import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'

vi.mock('react-i18next', async () => {
  const { tTest } = await import('./_i18nTestHelper')
  return { useTranslation: () => ({ t: tTest }) }
})

import { DynamicSchemaForm } from '../components/DynamicSchemaForm'

describe('DynamicSchemaForm — required fields without explicit primitive type', () => {
  it('renders a required property declared with anyOf (no top-level type) and parses its JSON value', () => {
    const onChange = vi.fn()
    const schema = JSON.stringify({
      type: 'object',
      required: ['to', 'from'],
      properties: {
        from: { type: 'string', description: 'Sender' },
        to: {
          description: 'Recipients',
          anyOf: [
            { type: 'string' },
            { type: 'array', items: { type: 'string' } },
          ],
        },
      },
    })
    render(<DynamicSchemaForm schema={schema} value={{}} onChange={onChange} />)

    expect(screen.getByLabelText(/from/i)).toBeInTheDocument()
    // "to" must be rendered even though it has no top-level `type`
    expect(screen.getByText(/^to/)).toBeInTheDocument()
    const textareas = screen.getAllByRole('textbox')
    // from (input) + to (multiline textarea)
    expect(textareas.length).toBe(2)
    fireEvent.change(textareas[1], { target: { value: '["user@example.com"]' } })
    expect(onChange).toHaveBeenCalledWith({ to: ['user@example.com'] })
  })

  it('renders union type arrays and object properties with the JSON fallback', () => {
    const schema = JSON.stringify({
      type: 'object',
      required: ['to', 'meta'],
      properties: {
        to: { type: ['string', 'array'], description: 'Recipients' },
        meta: { type: 'object' },
      },
    })
    render(<DynamicSchemaForm schema={schema} value={{}} onChange={vi.fn()} />)
    expect(screen.getByText(/^to/)).toBeInTheDocument()
    expect(screen.getByText(/^meta/)).toBeInTheDocument()
  })
})
