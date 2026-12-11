/**
 * PasswordRulesChecklist — the live indicator mirror of the backend rules.
 *
 * Four rules: min length (8), max length (128), at least one letter, at least
 * one digit. Satisfied rules render a check icon; unmet rules a radio icon.
 */
import { describe, it, expect, vi } from 'vitest'
import { render } from '@testing-library/react'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

import { PasswordRulesChecklist } from '../components/auth/PasswordRulesChecklist'

function icons(container: HTMLElement) {
  return {
    checked: container.querySelectorAll('[data-testid="CheckCircleOutlineIcon"]').length,
    unchecked: container.querySelectorAll('[data-testid="RadioButtonUncheckedIcon"]').length,
  }
}

describe('PasswordRulesChecklist', () => {
  it('renders all four backend rules', () => {
    const { container } = render(<PasswordRulesChecklist password="" />)
    const rules = Array.from(container.querySelectorAll('[data-rule]')).map((el) =>
      el.getAttribute('data-rule'),
    )
    expect(rules).toEqual(['length', 'maxLength', 'letter', 'digit'])
  })

  it('marks every rule satisfied for a compliant password', () => {
    const { container } = render(<PasswordRulesChecklist password="Password1" />)
    const { checked, unchecked } = icons(container)
    expect(checked).toBe(4)
    expect(unchecked).toBe(0)
  })

  it('leaves length/letter/digit unmet for an empty password', () => {
    const { container } = render(<PasswordRulesChecklist password="" />)
    const { checked, unchecked } = icons(container)
    // maxLength satisfied (0 <= 128); length, letter, digit unmet.
    expect(checked).toBe(1)
    expect(unchecked).toBe(3)
  })

  it('fails the max-length rule for an over-long password', () => {
    const long = 'a1'.repeat(80) // 160 chars, has letter + digit
    const { container } = render(<PasswordRulesChecklist password={long} />)
    const maxRule = container.querySelector('[data-rule="maxLength"]')
    expect(maxRule?.querySelector('[data-testid="RadioButtonUncheckedIcon"]')).not.toBeNull()
  })
})
