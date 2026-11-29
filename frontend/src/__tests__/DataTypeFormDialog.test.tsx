import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => vi.fn() }
})

const apiClientMock = {
  get: vi.fn().mockResolvedValue({ data: { items: [], total: 0 } }),
  post: vi.fn().mockResolvedValue({ data: { id: 'new-dt', name: 'Test Type' } }),
  put: vi.fn().mockResolvedValue({ data: { id: 'dt-1', name: 'Updated Type' } }),
  delete: vi.fn().mockResolvedValue({ data: {} }),
}

vi.mock('../api/apiClient', () => ({
  default: apiClientMock,
}))

const MOCK_DATA_TYPE = {
  id: 'dt-1',
  name: 'Incident Report',
  slug: 'incident-report',
  description: 'Standard incident report schema',
  fields: [
    { name: 'title', type: 'string' as const, required: true },
    { name: 'severity', type: 'enum' as const, enum_values: ['low', 'medium', 'high'], required: true },
  ],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

describe('DataTypeFormDialog', () => {
  const onClose = vi.fn()
  const onSaved = vi.fn().mockResolvedValue(undefined)

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('offers the Text (multi-line) field type and previews it as multi-line text (Phase 8)', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    // Name the data type and field so the preview row renders.
    const controlInput = (labelText: string): HTMLInputElement =>
      screen.getByText(labelText, { selector: 'label' })
        .closest('.MuiFormControl-root')!
        .querySelector('input') as HTMLInputElement
    fireEvent.change(controlInput('admin.dataTypes.name'), { target: { value: 'Notes' } })
    fireEvent.change(controlInput('admin.dataTypes.fieldName'), { target: { value: 'notes' } })
    // The type selector exposes the new text option.
    fireEvent.mouseDown(screen.getAllByLabelText('admin.dataTypes.fieldType')[0])
    fireEvent.click(screen.getByRole('option', { name: 'admin.dataTypes.type_text' }))
    await waitFor(() => {
      const preview = screen.getByTestId('resolved-schema-preview')
      expect(preview.textContent).toContain('notes')
      expect(preview.textContent).toContain('admin.dataTypes.typeTextMultiline')
    })
  })

  it('renders create mode with empty fields', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByText('admin.dataTypes.create')).toBeDefined()
      expect(screen.getByText('admin.dataTypes.addField')).toBeDefined()
    })
  })

  it('renders edit mode with pre-populated data', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={MOCK_DATA_TYPE} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByText('admin.dataTypes.edit')).toBeDefined()
      // Use getByDisplayValue to find pre-populated fields
      expect(screen.getByDisplayValue('Incident Report')).toBeDefined()
      expect(screen.getByDisplayValue('incident-report')).toBeDefined()
    })
  })

  it('adds a new field when Add Field is clicked', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      // Initially there is one field row (the default empty field)
      fireEvent.click(screen.getByText('admin.dataTypes.addField'))
    })
    // After clicking add, there should be more field name inputs
    const fieldNameInputs = screen.getAllByLabelText('admin.dataTypes.fieldName')
    expect(fieldNameInputs.length).toBeGreaterThanOrEqual(2)
  })

  it('removes a field when remove button is clicked', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={MOCK_DATA_TYPE} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      // There should be 2 field rows initially from MOCK_DATA_TYPE
      const removeButtons = screen.getAllByTestId('DeleteIcon')
      fireEvent.click(removeButtons[0])
    })
    // After removing one, only 1 field row should remain
    const fieldNameInputs = screen.getAllByLabelText('admin.dataTypes.fieldName')
    expect(fieldNameInputs.length).toBe(1)
  })

  it('shows a drag handle and reorder arrows for each field row', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={MOCK_DATA_TYPE} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByTestId('field-drag-handle-0')).toBeDefined()
    })
    const fieldCount = MOCK_DATA_TYPE.fields.length
    // One drag handle per field row.
    for (let i = 0; i < fieldCount; i++) {
      expect(screen.getByTestId(`field-drag-handle-${i}`)).toBeDefined()
    }
    // Explicit up/down arrows per row.
    expect(screen.getAllByRole('button', { name: 'admin.dataTypes.moveFieldUp' }).length).toBe(fieldCount)
    expect(screen.getAllByRole('button', { name: 'admin.dataTypes.moveFieldDown' }).length).toBe(fieldCount)
  })

  it('adds a new empty enum value row when Add Value is clicked', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    // Switch the first field to enum type
    await waitFor(() => {
      const typeSelects = screen.getAllByLabelText('admin.dataTypes.fieldType')
      fireEvent.mouseDown(typeSelects[0])
    })
    fireEvent.click(screen.getByRole('option', { name: 'admin.dataTypes.type_enum' }))

    // Initially no enum value rows
    expect(screen.queryByTestId('enum-value-row-0')).toBeNull()

    await waitFor(() => {
      fireEvent.click(screen.getByText('admin.dataTypes.addEnumValue'))
    })
    // A new empty row appears
    expect(screen.getByTestId('enum-value-row-0')).toBeDefined()
    const valueInput = screen.getByLabelText('admin.dataTypes.enumValue') as HTMLInputElement
    expect(valueInput.value).toBe('')

    // Clicking again adds a second row
    fireEvent.click(screen.getByText('admin.dataTypes.addEnumValue'))
    expect(screen.getByTestId('enum-value-row-1')).toBeDefined()
  })

  it('persists typed enum value and description, producing the object shape on save', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      fireEvent.change(screen.getAllByLabelText('admin.dataTypes.fieldName')[0], {
        target: { value: 'severity' },
      })
      const typeSelects = screen.getAllByLabelText('admin.dataTypes.fieldType')
      fireEvent.mouseDown(typeSelects[0])
    })
    fireEvent.click(screen.getByRole('option', { name: 'admin.dataTypes.type_enum' }))

    fireEvent.click(screen.getByText('admin.dataTypes.addEnumValue'))
    fireEvent.change(screen.getByLabelText('admin.dataTypes.enumValue'), {
      target: { value: 'high' },
    })
    fireEvent.change(screen.getByLabelText('admin.dataTypes.enumValueDescription'), {
      target: { value: 'Critical severity' },
    })
    // Value and description persist after typing
    expect(screen.getByDisplayValue('high')).toBeDefined()
    expect(screen.getByDisplayValue('Critical severity')).toBeDefined()

    // Save and inspect the payload shape
    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'Test DT' } })
    await waitFor(() => {
      fireEvent.click(screen.getByText('app.save'))
    })
    await waitFor(() => {
      expect(apiClientMock.post).toHaveBeenCalled()
    })
    const payload = apiClientMock.post.mock.calls[0][1] ?? apiClientMock.post.mock.calls[0][0]
    const body = payload.fields ? payload : payload.data
    const enumField = body.fields.find((f: { type: string }) => f.type === 'enum')
    expect(enumField.enum_values).toEqual([{ value: 'high', description: 'Critical severity' }])
  })

  it('removes an enum value row when its remove button is clicked', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog
        open={true}
        editDataType={{
          ...MOCK_DATA_TYPE,
          fields: [
            {
              name: 'severity',
              type: 'enum' as const,
              enum_values: ['low', { value: 'high', description: 'Critical' }],
              required: true,
            },
          ],
        }}
        onClose={onClose}
        onSaved={onSaved}
      />,
      { wrapper },
    )
    // Legacy string and object values both render
    await waitFor(() => {
      expect(screen.getByDisplayValue('low')).toBeDefined()
      expect(screen.getByDisplayValue('high')).toBeDefined()
      expect(screen.getByDisplayValue('Critical')).toBeDefined()
    })
    const removeButtons = screen.getAllByLabelText('admin.dataTypes.removeEnumValue')
    expect(removeButtons.length).toBe(2)

    // Remove the second row (the object value)
    fireEvent.click(removeButtons[1])
    await waitFor(() => {
      expect(screen.queryByDisplayValue('high')).toBeNull()
      expect(screen.getByDisplayValue('low')).toBeDefined()
    })
  })

  it('renders and edits legacy string enum values correctly', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={MOCK_DATA_TYPE} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByDisplayValue('low')).toBeDefined()
      expect(screen.getByDisplayValue('medium')).toBeDefined()
      expect(screen.getByDisplayValue('high')).toBeDefined()
    })
    // Editing a legacy string keeps it editable and persists
    const valueInput = screen.getByDisplayValue('low') as HTMLInputElement
    fireEvent.change(valueInput, { target: { value: 'lowest' } })
    expect(screen.getByDisplayValue('lowest')).toBeDefined()
  })

  it('calls onClose when cancel is clicked', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      fireEvent.click(screen.getByText('app.cancel'))
    })
    expect(onClose).toHaveBeenCalled()
  })

  it('calls onClose when dialog is closed after successful save', async () => {
    apiClientMock.post.mockResolvedValue({ data: { id: 'new-dt', name: 'Test Type' } })
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    await waitFor(() => {
      // Fill in the name field using getByRole to find the text input
      const nameInputs = screen.getAllByRole('textbox')
      const nameField = nameInputs[0]
      fireEvent.change(nameField, { target: { value: 'Test Data Type' } })
    })
    await waitFor(() => {
      const slugInputs = screen.getAllByRole('textbox')
      const slugField = slugInputs[1]
      fireEvent.change(slugField, { target: { value: 'test-data-type' } })
    })
    await waitFor(() => {
      fireEvent.click(screen.getByText('app.save'))
    })
    await waitFor(() => {
      expect(onClose).toHaveBeenCalled()
    })
  })

  it('renders both Fields and Schema source tabs and preserves content on tab switch', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={MOCK_DATA_TYPE} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    // Edit a field name in the guided tab
    const nameInputs = screen.getAllByLabelText('admin.dataTypes.fieldName')
    fireEvent.change(nameInputs[0], { target: { value: 'renamed_field' } })

    // Switch to source tab — content is preserved there too
    fireEvent.click(screen.getByText('admin.dataTypes.tabSource'))
    const sourceInput = screen.getByTestId('schema-source-input') as HTMLTextAreaElement
    expect(sourceInput.value).toContain('renamed_field')

    // Switch back — the guided edit was never discarded
    fireEvent.click(screen.getByText('admin.dataTypes.tabFields'))
    expect(screen.getByDisplayValue('renamed_field')).toBeDefined()
  })

  it('shows validation problems and only enables Apply after a valid source', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    fireEvent.click(screen.getByText('admin.dataTypes.tabSource'))

    // Invalid source: validate reports field-specific problems, Apply disabled
    const sourceInput = screen.getByTestId('schema-source-input') as HTMLTextAreaElement
    fireEvent.change(sourceInput, {
      target: { value: JSON.stringify({ type: 'object', properties: { broken: { type: 'mystery' } } }) },
    })
    apiClientMock.post.mockResolvedValueOnce({
      data: {
        valid: false,
        is_guided_representable: false,
        schema: null,
        fields: [],
        problems: [{ field: 'broken', message: 'unsupported type' }],
      },
    })
    fireEvent.click(screen.getByTestId('schema-source-validate'))
    await waitFor(() => {
      expect(screen.getByTestId('schema-source-problems')).toBeDefined()
    })
    expect((screen.getByTestId('schema-source-apply') as HTMLButtonElement).disabled).toBe(true)

    // Valid source: Apply becomes enabled and loads the projection
    fireEvent.change(sourceInput, {
      target: {
        value: JSON.stringify({
          type: 'object',
          properties: { title: { type: 'string' } },
          required: ['title'],
        }),
      },
    })
    apiClientMock.post.mockResolvedValueOnce({
      data: {
        valid: true,
        is_guided_representable: true,
        schema: { type: 'object', properties: { title: { type: 'string' } } },
        fields: [{ name: 'title', type: 'string', required: true }],
        problems: [],
      },
    })
    fireEvent.click(screen.getByTestId('schema-source-validate'))
    await waitFor(() => {
      expect(screen.getByTestId('schema-source-result')).toBeDefined()
    })
    const apply = screen.getByTestId('schema-source-apply') as HTMLButtonElement
    expect(apply.disabled).toBe(false)
    fireEvent.click(apply)
    await waitFor(() => {
      expect(screen.getByText('admin.dataTypes.tabFields')).toBeDefined()
    })
    fireEvent.click(screen.getByText('admin.dataTypes.tabFields'))
    expect(screen.getByDisplayValue('title')).toBeDefined()
  })

  it('opens source-only definitions in the source view with a warning and saves the schema', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog
        open={true}
        editDataType={{
          ...MOCK_DATA_TYPE,
          schema: {
            type: 'object',
            properties: {
              nested: { type: 'array', items: { type: 'object', additionalProperties: false } },
            },
          },
          is_guided_representable: false,
        }}
        onClose={onClose}
        onSaved={onSaved}
      />,
      { wrapper },
    )
    // Opens directly in the source view with the non-representable warning
    expect(screen.getByTestId('guided-blocked-warning')).toBeDefined()
    expect(screen.getByTestId('schema-source-input')).toBeDefined()

    // Guided tab is blocked; saving posts the canonical schema, not fields
    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'New Name' } })
    fireEvent.click(screen.getByTestId('save-data-type'))
    await waitFor(() => {
      expect(apiClientMock.put).toHaveBeenCalled()
    })
    const payload = apiClientMock.put.mock.calls[0][1]
    expect(payload.schema).toBeDefined()
    expect(payload.fields).toBeUndefined()
  })

  it('disables invalid child targets with a reason and shows the child structure inline', async () => {
    apiClientMock.get.mockImplementation((url: string) => {
      if (url === '/data-types') {
        return Promise.resolve({
          data: {
            items: [
              { ...MOCK_DATA_TYPE },
              {
                id: 'dt-child',
                name: 'Passenger',
                slug: 'passenger',
                description: null,
                fields: [{ name: 'seat', type: 'string', required: true }],
                child_references: [],
                child_reference_count: 0,
                created_at: '2026-01-01T00:00:00Z',
                updated_at: '2026-01-01T00:00:00Z',
              },
              {
                id: 'dt-parentish',
                name: 'HasChild',
                slug: 'has-child',
                description: null,
                fields: [{ name: 'x', type: 'string', required: true }],
                child_references: [
                  {
                    id: null,
                    field_name: 'x',
                    is_list: false,
                    child_data_type_id: 'dt-ischild',
                    child_data_type_name: 'IsChild',
                    child_data_type_slug: 'is-child',
                  },
                ],
                child_reference_count: 1,
                created_at: '2026-01-01T00:00:00Z',
                updated_at: '2026-01-01T00:00:00Z',
              },
              {
                id: 'dt-ischild',
                name: 'IsChild',
                slug: 'is-child',
                description: null,
                fields: [{ name: 'y', type: 'string', required: true }],
                child_references: [],
                child_reference_count: 0,
                dependent_parents: [{ id: 'dt-1', name: 'Incident Report', fields: [{ field_name: 'p', is_list: false }] }],
                created_at: '2026-01-01T00:00:00Z',
                updated_at: '2026-01-01T00:00:00Z',
              },
            ],
            total: 4,
            page: 1,
            page_size: 100,
          },
        })
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`))
    })
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={null} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    // Switch the first field to the child type
    await waitFor(() => {
      fireEvent.mouseDown(screen.getAllByLabelText('admin.dataTypes.fieldType')[0])
    })
    fireEvent.click(screen.getByRole('option', { name: 'admin.dataTypes.type_child' }))

    const picker = await screen.findByLabelText('admin.dataTypes.childSelect')
    fireEvent.mouseDown(picker)
    // Valid target selectable; invalid ones disabled with one-level reasons
    await waitFor(() => {
      const opts = screen.getAllByRole('option')
      expect(opts.some((o) => o.textContent === 'Passenger')).toBe(true)
    })
    const options = screen.getAllByRole('option')
    const passengerOption = options.find((o) => o.textContent === 'Passenger')
    expect(passengerOption).toBeDefined()
    fireEvent.click(passengerOption!)
    await waitFor(() => {
      // Child structure shown inline (one level)
      expect(screen.getByTestId('child-structure-0')).toBeDefined()
      expect(screen.getByTestId('child-structure-0').textContent).toContain('admin.dataTypes.childFieldsOf')
    })

    // Re-open the picker: disabled options carry the reasons
    fireEvent.mouseDown(screen.getAllByLabelText('admin.dataTypes.childSelect')[0])
    await waitFor(() => {
      const opts = screen.getAllByRole('option')
      expect(opts.some((o) => o.textContent?.includes('HasChild'))).toBe(true)
    })
    const options2 = screen.getAllByRole('option')
    const hasChildOption = options2.find((o) =>
      o.textContent?.includes('HasChild') && o.textContent.includes('admin.dataTypes.childHasChildDisabled'),
    )
    const isChildOption = options2.find((o) =>
      o.textContent?.includes('IsChild') && o.textContent.includes('admin.dataTypes.childIsChildDisabled'),
    )
    expect(hasChildOption).toBeDefined()
    expect(isChildOption).toBeDefined()
    expect(hasChildOption!.getAttribute('aria-disabled')).toBe('true')
    expect(isChildOption!.getAttribute('aria-disabled')).toBe('true')
  })

  it('toggles is_list on a field and round-trips it through the save payload', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog open={true} editDataType={MOCK_DATA_TYPE} onClose={onClose} onSaved={onSaved} />,
      { wrapper },
    )
    // Toggle the list switch on the first field row
    const listSwitches = screen.getAllByLabelText('admin.dataTypes.isList')
    fireEvent.click(listSwitches[0])
    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'List DT' } })
    fireEvent.click(screen.getByTestId('save-data-type'))
    await waitFor(() => {
      expect(apiClientMock.put).toHaveBeenCalled()
    })
    const payload = apiClientMock.put.mock.calls[0][1]
    expect(payload.fields[0].is_list).toBe(true)
  })

  it('shows the consumer warning when editing a data type used as a child', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog
        open={true}
        editDataType={{
          ...MOCK_DATA_TYPE,
          dependent_parents: [
            { id: 'dt-parent', name: 'Parent Type', fields: [{ field_name: 'passengers', is_list: true }] },
          ],
        }}
        onClose={onClose}
        onSaved={onSaved}
      />,
      { wrapper },
    )
    await waitFor(() => {
      expect(screen.getByTestId('consumer-warning')).toBeDefined()
    })
    expect(screen.getByText('admin.dataTypes.consumerWarning')).toBeDefined()
    expect(screen.getByText(/Parent Type ·/)).toBeDefined()
  })

  it('resets a non-representable edit back to the last valid guided definition on request', async () => {
    const { DataTypeFormDialog } = await import('../components/agents/DataTypeFormDialog')
    render(
      <DataTypeFormDialog
        open={true}
        editDataType={{
          ...MOCK_DATA_TYPE,
          schema: { type: 'object', properties: { a: { type: 'string' } } },
          is_guided_representable: false,
        }}
        onClose={onClose}
        onSaved={onSaved}
      />,
      { wrapper },
    )
    expect(screen.getByTestId('guided-blocked-warning')).toBeDefined()
    fireEvent.click(screen.getByText('admin.dataTypes.loadLastValidGuided'))
    await waitFor(() => {
      // Guided tab becomes active and editable again
      expect(screen.getByDisplayValue('Incident Report')).toBeDefined()
      expect(screen.getAllByLabelText('admin.dataTypes.fieldName').length).toBeGreaterThan(0)
    })
  })
})
