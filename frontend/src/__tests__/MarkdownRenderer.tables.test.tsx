import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import {
  MarkdownRenderer,
} from '../components/common/MarkdownRenderer'
import { normalizeMarkdownTables } from '../utils/markdown'

describe('MarkdownRenderer — GFM table normalization', () => {
  it('renders a confirmation preview table that omitted the delimiter row', () => {
    const markdown = [
      '**Create Data Type: airline-output**',
      '| Field | Value |',
      '| name | airline-output |',
      '| slug | airline-output |',
    ].join('\n')

    const { container } = render(<MarkdownRenderer content={markdown} />)

    expect(container.querySelectorAll('table')).toHaveLength(1)
    expect(container.querySelectorAll('th')).toHaveLength(2)
    expect(container.querySelectorAll('td')).toHaveLength(4)
    expect(container.textContent).toContain('airline-output')
  })

  it('does not duplicate a delimiter that is already present', () => {
    const markdown = [
      '| Field | Value |',
      '|-------|-------|',
      '| name | airline-output |',
    ].join('\n')

    const normalized = normalizeMarkdownTables(markdown)
    expect(normalized.match(/\|\s*-{3,}\s*\|/g)?.length).toBe(1)

    const { container } = render(<MarkdownRenderer content={markdown} />)
    expect(container.querySelectorAll('table')).toHaveLength(1)
  })

  it('renders multiple preview tables in one confirmation', () => {
    const markdown = [
      '**Create Data Type: out**',
      '| Field | Value |',
      '| name | out |',
      '',
      '**Update Agent Role: airline-agents**',
      '| Field | Value |',
      '| role_id | 123 |',
    ].join('\n')

    const { container } = render(<MarkdownRenderer content={markdown} />)
    expect(container.querySelectorAll('table')).toHaveLength(2)
  })

  it('leaves a single prose line containing a pipe untouched', () => {
    const markdown = 'Use A | B as the separator.'
    expect(normalizeMarkdownTables(markdown)).toBe(markdown)
  })
})
