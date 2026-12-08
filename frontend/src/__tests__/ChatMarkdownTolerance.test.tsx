/**
 * Regression tests: chatbot markdown must render tolerantly.
 *
 * Agent replies are LLM-authored markdown, which is frequently slightly
 * malformed (generics that look like HTML, headings without the space after
 * `#`, bullets without a space, single newlines used as line breaks). The chat
 * surface must still render it as formatted markdown instead of dropping to a
 * raw HTML/plain-text path.
 */
import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { ContentRenderer } from '../components/ContentRenderer'
import { MarkdownRenderer } from '../components/common/MarkdownRenderer'

describe('chat markdown tolerance', () => {
  it('still renders markdown when the message mentions a generic type like List<String>', () => {
    const content = [
      'The payload accepts a `List<String>` value.',
      '',
      '## Result',
      '',
      '**Done** — see below.',
    ].join('\n')

    const { container } = render(<ContentRenderer mode="auto" content={content} />)

    // Must still go through the markdown pipeline: heading + bold are formatted.
    expect(container.querySelector('h2')?.textContent).toBe('Result')
    expect(container.querySelector('strong')?.textContent).toContain('Done')
    // The raw markdown markers must not be visible.
    expect(container.textContent).not.toContain('## Result')
    expect(container.textContent).not.toContain('**Done**')
  })

  it('does not treat an angle-bracket token at the start of a line as an HTML document', () => {
    const content = '<T> is the placeholder type.\n\n- one\n- two'
    const { container } = render(<ContentRenderer mode="auto" content={content} />)

    expect(container.querySelectorAll('li')).toHaveLength(2)
    expect(container.textContent).toContain('<T> is the placeholder type.')
  })

  it('renders single newlines as line breaks (remark-breaks behaviour)', () => {
    const content = 'Line one\nLine two'
    const { container } = render(<MarkdownRenderer content={content} />)

    expect(container.querySelectorAll('br')).toHaveLength(1)
  })

  it('renders headings written without a space after the hashes', () => {
    const { container } = render(<MarkdownRenderer content={'##Heading\n\nbody'} />)
    expect(container.querySelector('h2')?.textContent).toBe('Heading')
  })

  it('renders bullets written without a space after the marker', () => {
    const { container } = render(<MarkdownRenderer content={'-first\n-second\n-third'} />)
    expect(container.querySelectorAll('li')).toHaveLength(3)
  })

  it('renders bullets written with a unicode bullet character', () => {
    const { container } = render(<MarkdownRenderer content={'• alpha\n• beta'} />)
    expect(container.querySelectorAll('li')).toHaveLength(2)
  })

  it('leaves fenced code blocks untouched by heading/bullet normalisation', () => {
    const content = ['```', '#not a heading', '-not a bullet', '```'].join('\n')
    const { container } = render(<MarkdownRenderer content={content} />)

    const code = container.querySelector('pre code')
    expect(code?.textContent).toContain('#not a heading')
    expect(code?.textContent).toContain('-not a bullet')
    expect(container.querySelector('h1')).toBeNull()
    expect(container.querySelector('li')).toBeNull()
  })

  it('keeps an unpaired tag mentioned in prose visible instead of parsing it as HTML', () => {
    const content = 'Use <div> to wrap the block, and <T> as the placeholder.'
    const { container } = render(<MarkdownRenderer content={content} />)

    expect(container.textContent).toContain('<div>')
    expect(container.textContent).toContain('<T>')
    expect(container.querySelector('div.result-markdown > div')).toBeNull()
  })

  it('does not split <br> inside inline code', () => {
    const { container } = render(<MarkdownRenderer content={'The token `<br>` means a break.'} />)

    expect(container.querySelector('br')).toBeNull()
    expect(container.querySelector('code')?.textContent).toBe('<br>')
  })
})
