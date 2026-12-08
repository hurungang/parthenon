/**
 * Markdown + embedded HTML: `rehype-raw` must render real HTML that appears
 * inside markdown replies (inline formatting, collapsible blocks, …), while
 * `rehype-sanitize` must strip anything dangerous.
 */
import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { MarkdownRenderer } from '../components/common/MarkdownRenderer'
import { ContentRenderer } from '../components/ContentRenderer'

describe('MarkdownRenderer — embedded HTML', () => {
  it('renders inline HTML alongside markdown', () => {
    const content = 'Press <kbd>Ctrl</kbd> + <kbd>C</kbd> to copy **this**.'
    const { container } = render(<MarkdownRenderer content={content} />)

    expect(container.querySelectorAll('kbd')).toHaveLength(2)
    expect(container.querySelector('strong')?.textContent).toBe('this')
  })

  it('renders block-level HTML nested in markdown', () => {
    const content = [
      '## Details',
      '',
      '<details>',
      '<summary>Show more</summary>',
      '',
      'Hidden **markdown** body.',
      '',
      '</details>',
    ].join('\n')

    const { container } = render(<MarkdownRenderer content={content} />)

    expect(container.querySelector('h2')?.textContent).toBe('Details')
    expect(container.querySelector('details')).not.toBeNull()
    expect(container.querySelector('summary')?.textContent).toBe('Show more')
    expect(container.querySelector('strong')?.textContent).toBe('markdown')
  })

  it('renders markdown containing inline HTML through ContentRenderer', () => {
    const content = 'Water is H<sub>2</sub>O and **safe** to drink.'
    const { container } = render(<ContentRenderer mode="auto" content={content} />)

    expect(container.querySelector('sub')?.textContent).toBe('2')
    expect(container.querySelector('strong')?.textContent).toBe('safe')
  })

  it('strips script tags embedded in markdown', () => {
    const content = 'Hello <script>window.__xss = true</script> world'
    const { container } = render(<MarkdownRenderer content={content} />)

    expect(container.querySelector('script')).toBeNull()
    expect(container.textContent).not.toContain('window.__xss')
    expect(container.textContent).toContain('Hello')
  })

  it('strips event-handler attributes', () => {
    const content = '<img src="https://example.com/x.png" onerror="alert(1)" />'
    const { container } = render(<MarkdownRenderer content={content} />)

    const img = container.querySelector('img')
    expect(img).not.toBeNull()
    expect(img?.getAttribute('onerror')).toBeNull()
  })
})
