import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { StructuredInputForm, validateStructuredInput } from '../components/agents/StructuredInputForm'
import type { AgentDataType, AgentDataTypeField } from '../types'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const PASSENGER: AgentDataType = {
  id: 'dt-passenger',
  name: 'Passenger',
  slug: 'passenger',
  description: null,
  fields: [
    { name: 'name', type: 'string', required: true },
    { name: 'type', type: 'enum', enum_values: ['adult', 'child'], required: true },
    { name: 'bags', type: 'number', required: false },
  ],
  created_at: '',
  updated_at: '',
}

const BOOKING_INPUT: AgentDataType = {
  id: 'dt-booking',
  name: 'BookingRequest',
  slug: 'booking-request',
  description: null,
  fields: [
    { name: 'destination', type: 'string', required: true },
    { name: 'depart_date', type: 'date', required: true },
    { name: 'insured', type: 'boolean', required: false },
    { name: 'cabin', type: 'enum', enum_values: ['economy', 'business'], required: true },
    {
      name: 'passengers',
      type: 'child',
      is_list: true,
      required: true,
      child_data_type_id: 'dt-passenger',
      child_data_type_slug: 'passenger',
    },
  ],
  created_at: '',
  updated_at: '',
}

describe('StructuredInputForm (task 5.11)', () => {
  it('derives type-appropriate controls from the contract', () => {
    render(
      <StructuredInputForm
        dataType={BOOKING_INPUT}
        value={{}}
        onChange={vi.fn()}
        registry={[PASSENGER]}
      />,
    )
    expect(screen.getByLabelText('destination *')).toBeDefined()
    // The MUI fixed-format date picker associates its label with both the
    // field group and the section list — match any of them.
    expect(screen.getAllByLabelText('depart_date *').length).toBeGreaterThan(0)
    expect(screen.getAllByText('cabin *').length).toBeGreaterThan(0)
    expect(screen.getByTestId('structured-input-form')).toBeDefined()
  })

  it('renders list fields as repeatable rows with add/remove', () => {
    const onChange = vi.fn()
    render(
      <StructuredInputForm
        dataType={BOOKING_INPUT}
        value={{}}
        onChange={onChange}
        registry={[PASSENGER]}
      />,
    )
    // Add a passenger row → structured record gains an array entry.
    fireEvent.click(screen.getByTestId('add-row-passengers'))
    expect(onChange).toHaveBeenCalledWith({ passengers: [{}] })
  })

  it('removes a passenger row', () => {
    const onChange = vi.fn()
    render(
      <StructuredInputForm
        dataType={BOOKING_INPUT}
        value={{ passengers: [{ name: 'A', type: 'adult', bags: 1 }, { name: 'B', type: 'child' }] }}
        onChange={onChange}
        registry={[PASSENGER]}
      />,
    )
    fireEvent.click(screen.getByTestId('remove-row-passengers-1'))
    expect(onChange).toHaveBeenCalledWith({ passengers: [{ name: 'A', type: 'adult', bags: 1 }] })
  })

  it('renders nested child groups with the child definition fields', () => {
    render(
      <StructuredInputForm
        dataType={BOOKING_INPUT}
        value={{ passengers: [{ name: '', type: 'adult' }] }}
        onChange={vi.fn()}
        registry={[PASSENGER]}
      />,
    )
    // Passenger is the child data type name shown in the group header.
    expect(screen.getByText('Passenger')).toBeDefined()
    // Child fields render as controls inside the nested group.
    expect(screen.getByLabelText('name *')).toBeDefined()
    expect(screen.getAllByText('type *').length).toBeGreaterThan(0)
  })

  it('limits enum selects to the allowed values', () => {
    render(
      <StructuredInputForm
        dataType={BOOKING_INPUT}
        value={{ passengers: [{ name: 'Ann', type: 'adult' }] }}
        onChange={vi.fn()}
        registry={[PASSENGER]}
      />,
    )
    // Selects expose only the allowed options (plus the empty placeholder):
    // open the cabin enum select and count the rendered option roles.
    const cabinLabel = screen.getAllByText('cabin *')[0]
    const cabinControl = cabinLabel.closest('.MuiFormControl-root') as HTMLElement
    fireEvent.mouseDown(cabinControl.querySelector('[role="combobox"]') as HTMLElement)
    const options = screen.getAllByRole('option')
    expect(options.map((o) => o.textContent)).toEqual(['economy', 'business']) // no placeholder — only defined options
  })

  // ── Phase 8: text field type + visible descriptions ─────────────────────────

  it('renders text fields as multiline textareas keeping string values', () => {
    const onChange = vi.fn()
    const NOTES: AgentDataType = {
      id: 'dt-notes',
      name: 'Notes',
      slug: 'notes',
      description: null,
      fields: [{ name: 'notes', type: 'text', required: true, description: 'Free-form context' }],
      created_at: '',
      updated_at: '',
    }
    render(<StructuredInputForm dataType={NOTES} value={{}} onChange={onChange} />)
    const area = screen.getByLabelText('notes *') as HTMLTextAreaElement
    expect(area.tagName).toBe('TEXTAREA')
    fireEvent.change(area, { target: { value: 'line1\nline2' } })
    expect(onChange).toHaveBeenCalledWith({ notes: 'line1\nline2' })
    // The field description renders as the secondary line.
    expect(screen.getByText('Free-form context')).toBeDefined()
  })

  it('renders every field description as a secondary helper line', () => {
    const DESCRIBED: AgentDataType = {
      id: 'dt-described',
      name: 'Described',
      slug: 'described',
      description: null,
      fields: [
        { name: 'city', type: 'string', required: true, description: 'Departure city code' },
        { name: 'priority', type: 'enum', enum_values: ['low', 'high'], description: 'Urgency of the request' },
      ],
      created_at: '',
      updated_at: '',
    }
    render(<StructuredInputForm dataType={DESCRIBED} value={{}} onChange={vi.fn()} />)
    expect(screen.getByText('Departure city code')).toBeDefined()
    expect(screen.getByText('Urgency of the request')).toBeDefined()
  })
})

describe('validateStructuredInput', () => {
  it('blocks a submission missing required fields', () => {
    const errors = validateStructuredInput(BOOKING_INPUT.fields, {}, [PASSENGER])
    expect(errors['destination']).toBe('agents.launch.requiredField')
    expect(errors['depart_date']).toBe('agents.launch.requiredField')
    expect(errors['cabin']).toBe('agents.launch.requiredField')
    expect(errors['passengers']).toBe('agents.launch.requiredField')
  })

  it('flags enum values outside the allowed set', () => {
    const errors = validateStructuredInput(
      BOOKING_INPUT.fields,
      { destination: 'PAR', depart_date: '2026-01-01', cabin: 'first', passengers: [{ name: 'A', type: 'adult' }] },
      [PASSENGER],
    )
    expect(errors['cabin']).toBe('agents.launch.enumNotAllowed')
  })

  it('validates each list row of a child field one level deep', () => {
    const errors = validateStructuredInput(
      BOOKING_INPUT.fields,
      {
        destination: 'PAR',
        depart_date: '2026-01-01',
        cabin: 'economy',
        passengers: [
          { name: 'Ann', type: 'adult' },
          { name: '', type: 'child' },
        ],
      },
      [PASSENGER],
    )
    expect(errors['passengers[1].name']).toBe('agents.launch.requiredField')
    expect(errors['passengers[0].name']).toBeUndefined()
  })

  it('rejects non-numeric values in number fields', () => {
    const fields: AgentDataTypeField[] = [{ name: 'quantity', type: 'number', required: true }]
    const errors = validateStructuredInput(fields, { quantity: 'two' as unknown as number })
    expect(errors['quantity']).toBe('agents.launch.notANumber')
  })

  it('passes a fully valid structured payload', () => {
    const errors = validateStructuredInput(
      BOOKING_INPUT.fields,
      {
        destination: 'PAR',
        depart_date: '2026-01-01',
        insured: true,
        cabin: 'economy',
        passengers: [{ name: 'Ann', type: 'adult', bags: 2 }],
      },
      [PASSENGER],
    )
    expect(Object.keys(errors)).toHaveLength(0)
  })
})
