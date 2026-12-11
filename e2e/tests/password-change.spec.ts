import { expect, test, type Page, type Route } from '@playwright/test'
import {
  mockApiCatchAllProxyAware,
  mockHealth,
  mockIdentityStatus,
  mockTelemetry,
} from './_helpers'

/**
 * Signed-in password change — mocked-route journeys.
 *
 * A platform-issued session changes its password and stays signed in (the
 * re-minted token replaces the stored one); a wrong current password is
 * rendered inline without signing out (400, not 401); a federated session is
 * routed to its identity provider. Backend mocked via `page.route()`.
 */

test.describe.configure({ timeout: 60_000 })

const NEW_PASSWORD = 'E2ePassword1'

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

/** A decodable JWT carrying the platform-account marker (unverified read). */
function platformToken(extra: Record<string, unknown>) {
  const header = Buffer.from(JSON.stringify({ alg: 'RS256', typ: 'JWT' })).toString(
    'base64',
  )
  const exp = Math.floor(Date.now() / 1000) + 7200
  const payload = Buffer.from(
    JSON.stringify({
      sub: 'platform_account:e2e',
      email: 'owner@e2e.test',
      platform_account: true,
      tenant: 'acme',
      iat: 0,
      exp,
      ...extra,
    }),
  ).toString('base64')
  return `${header}.${payload}.fake-sig`
}

// The re-minted token must itself be a decodable JWT so the acting session
// stays authenticated after `setToken` (a non-JWT would drop the session).
const REMINTED = platformToken({ jti: 'reminted' })

async function setupChange(page: Page, claims: Record<string, unknown>) {
  await mockApiCatchAllProxyAware(page)
  await mockHealth(page)
  await mockIdentityStatus(page)
  await mockTelemetry(page)

  await page.addInitScript((token) => {
    localStorage.setItem('access_token', token)
  }, platformToken(claims))

  await page.route(/\/auth\/password\/change$/, async (route) => {
    const body = route.request().postDataJSON() as { current_password: string }
    if (body.current_password === 'WrongPassword1') {
      return json(route, 400, {
        detail: { code: 'invalid_current_password', message: 'incorrect' },
      })
    }
    return json(route, 200, {
      status: 'changed',
      access_token: REMINTED,
      token_type: 'bearer',
      credential_version: 2,
      account_wide: true,
      note: 'This change applies to your account everywhere.',
      delivery: {
        outcome: 'unavailable',
        detail: 'platform email is not configured',
        delivery_id: null,
      },
      email_status: 'verified',
      email_verification_required: false,
    })
  })
}

async function fillChange(page: Page, current: string) {
  await page.getByTestId('change-current-password').locator('input').fill(current)
  await page.getByTestId('change-new-password').locator('input').fill(NEW_PASSWORD)
  await page
    .getByTestId('change-confirm-password')
    .locator('input')
    .fill(NEW_PASSWORD)
}

test.describe('Password change (mocked)', () => {
  test('shows the account-wide notice and keeps this device signed in on success', async ({
    page,
  }) => {
    await setupChange(page, {})
    await page.goto('/settings/security')

    await expect(page.getByTestId('change-password-form')).toBeVisible()
    await expect(
      page.getByText('This account is shared across workspaces'),
    ).toBeVisible()

    await fillChange(page, 'OldPassword1')
    await page.getByTestId('change-password-submit').click()

    await expect(page.getByTestId('change-password-success')).toBeVisible()
    // The re-minted token replaces the stored one — this tab stays signed in.
    const stored = await page.evaluate(() => localStorage.getItem('access_token'))
    expect(stored).toBe(REMINTED)
    // The mail outcome is reported honestly (not upgraded to "sent").
    await expect(page.getByTestId('change-mail-delivery')).toHaveAttribute(
      'data-outcome',
      'unavailable',
    )
  })

  test('a wrong current password is inline and does not sign the user out', async ({
    page,
  }) => {
    await setupChange(page, {})
    await page.goto('/settings/security')
    await expect(page.getByTestId('change-password-form')).toBeVisible()

    const before = await page.evaluate(() => localStorage.getItem('access_token'))
    await fillChange(page, 'WrongPassword1')
    await page.getByTestId('change-password-submit').click()

    await expect(page.getByText('Current password is incorrect.')).toBeVisible()
    // Still on the form; the session token is untouched (no 401 logout).
    await expect(page.getByTestId('change-password-form')).toBeVisible()
    expect(await page.evaluate(() => localStorage.getItem('access_token'))).toBe(before)
    await expect(page).toHaveURL(/\/settings\/security$/)
  })

  test('a federated session is routed to its identity provider', async ({ page }) => {
    await setupChange(page, { platform_account: false, sub: 'oidc:e2e' })
    await page.goto('/settings/security')
    await expect(page.getByTestId('federated-password-notice')).toBeVisible()
    await expect(page.getByTestId('change-password-form')).toHaveCount(0)
  })
})
