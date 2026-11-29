import { describe, it, expect } from 'vitest'
import {
  agentTypeToDraftComposition,
  normaliseStoredResultType,
} from '../components/agents/agentTypeToDraftComposition'
import type { AgentType } from '../types'

function agent(overrides: Partial<AgentType>): AgentType {
  return {
    id: 'at-1',
    name: 'test-agent',
    description: null,
    identity_id: null,
    role_id: null,
    model_id: null,
    system_instruction: null,
    input_type: 'none',
    input_schema: null,
    output_type: 'auto',
    output_schema: null,
    output_data_type_id: null,
    output_data_type_name: null,
    is_active: true,
    created_at: '',
    updated_at: '',
    ...overrides,
  }
}

describe('agentTypeToDraftComposition — unified agent IO contract (5.9/5.14)', () => {
  it('maps the input contract slot onto the draft (inputDataTypeId)', () => {
    const draft = agentTypeToDraftComposition(
      agent({ input_type: 'typed', input_data_type_id: 'dt-in-1' }),
    )
    expect(draft.inputType).toBe('typed')
    expect(draft.inputDataTypeId).toBe('dt-in-1')
  })

  it('drafts an agent without an input contract with a null input data type', () => {
    const draft = agentTypeToDraftComposition(agent({ input_type: 'none' }))
    expect(draft.inputDataTypeId).toBeNull()
  })

  it('normalises a legacy auto task agent to text with a legacy marker', () => {
    const draft = agentTypeToDraftComposition(agent({ output_type: 'auto' }))
    expect(draft.outputType).toBe('text')
    expect(draft.legacyAuto).toBe(true)
    expect(normaliseStoredResultType(agent({ output_type: 'auto' }))).toBe('text')
  })

  it('normalises legacy stored values (auto / markdown / json) to text for conversational agents too', () => {
    for (const output_type of ['auto', 'markdown', 'json'] as const) {
      const draft = agentTypeToDraftComposition(
        agent({ output_type, input_type: 'conversation' }),
      )
      expect(draft.outputType).toBe('text')
      expect(normaliseStoredResultType(agent({ output_type, input_type: 'conversation' }))).toBe(
        'text',
      )
    }
    // Legacy `auto` keeps the legacy marker.
    const legacy = agentTypeToDraftComposition(
      agent({ output_type: 'auto', input_type: 'conversation' }),
    )
    expect(legacy.legacyAuto).toBe(true)
  })

  it('keeps explicit declared types untouched (text / typed) and maps legacy json/markdown to text', () => {
    for (const output_type of ['text', 'typed'] as const) {
      expect(normaliseStoredResultType(agent({ output_type }))).toBe(output_type)
      const draft = agentTypeToDraftComposition(agent({ output_type, legacy_auto: false }))
      expect(draft.legacyAuto).toBe(false)
    }
    for (const output_type of ['json', 'markdown'] as const) {
      expect(normaliseStoredResultType(agent({ output_type }))).toBe('text')
    }
  })

  it('maps the output data type onto the draft', () => {
    const draft = agentTypeToDraftComposition(
      agent({ output_type: 'typed', output_data_type_id: 'dt-out-1' }),
    )
    expect(draft.outputType).toBe('typed')
    expect(draft.outputDataTypeId).toBe('dt-out-1')
  })
})
