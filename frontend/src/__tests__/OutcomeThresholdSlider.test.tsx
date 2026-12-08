import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'

const stableT = (k: string, opts?: Record<string, unknown>) =>
  opts ? `${k}:${JSON.stringify(opts)}` : k
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: stableT }),
}))

import { OutcomeThresholdSlider } from '../components/decisionTools/OutcomeThresholdSlider'

function renderSlider(confirm = 0.7, act = 0.9) {
  const onChange = vi.fn()
  const utils = render(
    <OutcomeThresholdSlider
      confirmThreshold={confirm}
      actThreshold={act}
      onChange={onChange}
    />,
  )
  return { onChange, ...utils }
}

describe('OutcomeThresholdSlider', () => {
  it('renders two handles, the confidence axis and three outcome bands', () => {
    renderSlider()
    expect(screen.getByText('decisionTools.confidenceAxis')).toBeInTheDocument()
    expect(screen.getAllByRole('slider')).toHaveLength(2)
    expect(
      screen.getByRole('slider', { name: 'decisionTools.confirmThreshold' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('slider', { name: 'decisionTools.actThreshold' }),
    ).toBeInTheDocument()
    // The legend names the three possible outcome values with their ranges.
    expect(screen.getByText(/decisionTools\.outcomeEscalate/)).toBeInTheDocument()
    expect(screen.getByText(/decisionTools\.outcomeConfirm/)).toBeInTheDocument()
    expect(screen.getByText(/decisionTools\.outcomeAct/)).toBeInTheDocument()
    expect(screen.getByText(/outcomeBelow/)).toHaveTextContent('70%')
    expect(screen.getByText(/outcomeBand/)).toHaveTextContent('70%')
    expect(screen.getByText(/outcomeBand/)).toHaveTextContent('90%')
    expect(screen.getByText(/outcomeAtOrAbove/)).toHaveTextContent('90%')
  })

  it('reports the current handle percentages through aria values', () => {
    renderSlider(0.65, 0.85)
    expect(
      screen.getByRole('slider', { name: 'decisionTools.confirmThreshold' }),
    ).toHaveAttribute('aria-valuetext', '65%')
    expect(
      screen.getByRole('slider', { name: 'decisionTools.actThreshold' }),
    ).toHaveAttribute('aria-valuetext', '85%')
  })

  it('moves a handle with the keyboard and keeps confirm ≤ act', () => {
    const { onChange } = renderSlider(0.5, 0.6)
    const actHandle = screen.getByRole('slider', {
      name: 'decisionTools.actThreshold',
    })
    fireEvent.keyDown(actHandle, { key: 'ArrowLeft' })
    const [confirmArg, actArg] = onChange.mock.calls[0]
    expect(confirmArg).toBeLessThanOrEqual(actArg)
    expect(confirmArg).toBeCloseTo(0.5, 5)
    expect(actArg).toBeCloseTo(0.59, 5)
  })

  it('normalises an inverted pair so the bands never render crossed', () => {
    renderSlider(0.95, 0.4)
    // confirm is clamped to the lower value and act to the higher one.
    expect(
      screen.getByRole('slider', { name: 'decisionTools.confirmThreshold' }),
    ).toHaveAttribute('aria-valuetext', '40%')
    expect(
      screen.getByRole('slider', { name: 'decisionTools.actThreshold' }),
    ).toHaveAttribute('aria-valuetext', '95%')
  })

  it('can be disabled', () => {
    render(
      <OutcomeThresholdSlider
        confirmThreshold={0.7}
        actThreshold={0.9}
        onChange={vi.fn()}
        disabled
      />,
    )
    for (const handle of screen.getAllByRole('slider')) {
      expect(handle).toBeDisabled()
    }
  })
})
