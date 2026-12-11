/**
 * Client-side mirror of the backend password rule set.
 *
 * The authoritative rules live in `validate_password_rules`
 * (`backend/app/services/tenancy/platform_account_auth_service.py`): at least 8
 * characters, at most 128, at least one letter and at least one digit. These
 * helpers drive the live checklist and the submit-button state only — the
 * server still rejects a weak candidate and its refusal is rendered inline.
 */

export type PasswordRuleKey = 'length' | 'maxLength' | 'letter' | 'digit'

export interface PasswordRuleResult {
  key: PasswordRuleKey
  satisfied: boolean
}

/** Evaluate a candidate password against every backend rule. */
export function evaluatePasswordRules(password: string): PasswordRuleResult[] {
  return [
    { key: 'length', satisfied: password.length >= 8 },
    { key: 'maxLength', satisfied: password.length <= 128 },
    { key: 'letter', satisfied: /[A-Za-z]/.test(password) },
    { key: 'digit', satisfied: /[0-9]/.test(password) },
  ]
}

/** True when every backend rule is satisfied. */
export function isPasswordValid(password: string): boolean {
  return evaluatePasswordRules(password).every((rule) => rule.satisfied)
}
