import { describe, it, expect } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { HelpPopover } from '../components/common/HelpPopover'

/**
 * Shared `?` help control used by the concise configuration surfaces.
 *
 * The control must be discoverable and accessible (named button + tooltip),
 * reveal the explanation on demand, and dismiss with Escape while returning
 * focus to the trigger.
 */
function renderHelp() {
  return render(
    <HelpPopover
      ariaLabel="Help"
      title="Section help"
      testId="demo-help"
    >
      <p>The full explanation lives here.</p>
    </HelpPopover>,
  )
}

describe('HelpPopover', () => {
  it('renders an accessible help button with the tooltip label', () => {
    renderHelp()

    const button = screen.getByRole('button', { name: 'Help' })
    expect(button).toBeInTheDocument()
    expect(button).toHaveAttribute('data-testid', 'demo-help')
    expect(button).toHaveAttribute('aria-haspopup', 'dialog')
    expect(button).toHaveAttribute('aria-expanded', 'false')
  })

  it('keeps the explanation hidden until the button is activated', () => {
    renderHelp()
    expect(screen.queryByTestId('demo-help-content')).toBeNull()
    expect(screen.queryByText('The full explanation lives here.')).toBeNull()
  })

  it('opens a labelled dialog popover with the title and content', async () => {
    renderHelp()

    fireEvent.click(screen.getByTestId('demo-help'))

    const panel = await screen.findByTestId('demo-help-content')
    expect(panel).toHaveAttribute('role', 'dialog')
    // The panel is labelled by its heading.
    const headingId = panel.getAttribute('aria-labelledby')
    expect(headingId).toBeTruthy()
    expect(document.getElementById(headingId as string)?.textContent).toBe(
      'Section help',
    )
    expect(panel.textContent).toContain('The full explanation lives here.')
    expect(screen.getByTestId('demo-help')).toHaveAttribute('aria-expanded', 'true')
  })

  it('dismisses on Escape and returns focus to the trigger', async () => {
    renderHelp()

    const button = screen.getByTestId('demo-help')
    button.focus()
    fireEvent.click(button)

    const panel = await screen.findByTestId('demo-help-content')
    fireEvent.keyDown(panel, { key: 'Escape', code: 'Escape' })

    await waitFor(() => {
      expect(screen.queryByTestId('demo-help-content')).toBeNull()
    })
    expect(button).toHaveFocus()
  })

  it('accepts a string body (translated copy) as well as nodes', async () => {
    render(
      <HelpPopover ariaLabel="Help" title="Scope" testId="string-help">
        Plain translated sentence.
      </HelpPopover>,
    )

    fireEvent.click(screen.getByTestId('string-help'))
    const panel = await screen.findByTestId('string-help-content')
    expect(panel.textContent).toContain('Plain translated sentence.')
  })
})
