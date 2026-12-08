import { describe, it, expect } from 'vitest'
import type { DecisionToolQuestion } from '../api/decisionToolsApi'
import {
  buildContractFields,
  contractDiffers,
  contractSignature,
  savedContractFields,
} from '../utils/decisionContract'

function question(overrides: Partial<DecisionToolQuestion> = {}): DecisionToolQuestion {
  return {
    ordering: 0,
    question_key: 'approve',
    question_type: 'choice',
    instructions: 'Approve?',
    criteria_options: { yes: 'approve', no: 'reject' },
    is_required: true,
    ...overrides,
  }
}

describe('decision contract helpers', () => {
  it('derives choice options from the question criteria', () => {
    const fields = buildContractFields([question()])
    expect(fields).toEqual([
      { key: 'approve', type: 'choice', required: true, options: ['yes', 'no'] },
    ])
  })

  it('derives the rubric for score questions and nothing for noul', () => {
    const fields = buildContractFields([
      question({ question_key: 'confidence', question_type: 'score', criteria_options: ['low', 'high'] }),
      question({ question_key: 'approved', question_type: 'noul', criteria_options: null }),
    ])
    expect(fields[0]).toMatchObject({ key: 'confidence', type: 'score', rubric: ['low', 'high'] })
    expect(fields[1]).toMatchObject({ key: 'approved', type: 'noul' })
    expect(fields[1].options).toBeUndefined()
    expect(fields[1].rubric).toBeUndefined()
  })

  it('skips blank question keys and empty options', () => {
    const fields = buildContractFields([
      question({ question_key: '  ' }),
      question({ criteria_options: { '': 'none' } }),
    ])
    expect(fields.map((f) => f.key)).toEqual(['approve'])
    expect(fields[0].options).toEqual([])
  })

  it('projects a saved contract document into the preview shape', () => {
    const saved = savedContractFields({
      version: 1,
      fields: [
        {
          key: 'slot',
          type: 'choice',
          required: true,
          options: [
            { key: 'flight_1', description: 'first' },
            { key: 'flight_2', description: 'second' },
          ],
        },
        { key: 'score', type: 'score', required: false, rubric: ['low', 'high'] },
        { key: 'ok', type: 'noul', required: true },
      ],
    })
    expect(saved).toEqual([
      { key: 'slot', type: 'choice', required: true, options: ['flight_1', 'flight_2'] },
      { key: 'score', type: 'score', required: false, rubric: ['low', 'high'] },
      { key: 'ok', type: 'noul', required: true },
    ])
  })

  it('treats a missing contract as empty', () => {
    expect(savedContractFields(null)).toEqual([])
    expect(savedContractFields(undefined)).toEqual([])
    expect(savedContractFields({} as never)).toEqual([])
  })

  it('compares live and saved contracts order-sensitively', () => {
    const live = buildContractFields([question()])
    const same = savedContractFields({
      version: 1,
      fields: [
        {
          key: 'approve',
          type: 'choice',
          required: true,
          options: [{ key: 'yes', description: 'approve' }, { key: 'no', description: 'reject' }],
        },
      ],
    })
    expect(contractDiffers(live, same)).toBe(false)

    const added = buildContractFields([question(), question({ question_key: 'extra' })])
    expect(contractDiffers(added, same)).toBe(true)
    expect(contractSignature(added)).not.toBe(contractSignature(same))
  })

  it('reports a change when the required flag changes', () => {
    const live = buildContractFields([question({ is_required: false })])
    const saved = savedContractFields({
      version: 1,
      fields: [{ key: 'approve', type: 'choice', required: true, options: [{ key: 'yes' }] }],
    })
    expect(contractDiffers(live, saved)).toBe(true)
  })
})
