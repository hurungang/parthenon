import { expect, test, type Page, type Route } from '@playwright/test'
import {
  mockApiCatchAllProxyAware,
  mockHealth,
  mockIdentityStatus,
  mockTelemetry,
} from './_helpers'

/**
 * Password reset — mocked-route user journey (no live backend).
 *
 * Covers the full public flow and the link-state panels:
 *   request → neutral confirmation → open reset link → weak password blocked
 *   client-side → valid reset → signed out (no session stored) → continue to
 *   sign in; plus the expired and used link panels.
 *
 * The reset email never leaves the system here — the backend is mocked via
 * `page.route()`, and the raw token is passed on the reset URL exactly like the
 * emailed link would carry it.
 */

test.describe.configure({ timeout: 60_000 })

const RESET_PASSWORD = 'E2ePassword1'

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function setupPublic(page: Page) {
  // Catch-all FIRST (lowest priority); specific routes registered afterwards win.
  await mockApiCatchAllProxyAware(page)
  await mockHealth(page)
  await mockIdentityStatus(page)
  await mockTelemetry(page)

  await page.route(/\/auth\/password-reset\/capability$/, (route) =>
    json(route, 200, {
      email_available: true,
      email_status: 'working',
      reset_link_ttl_minutes: 30,
      unavailable_message: null,
    }),
  )

  await page.route(/\/auth\/password-reset\/request$/, (route) =>
    json(route, 200, {
      status: 'acknowledged',
      message:
        'If an account exists for this address, a password reset link will be sent.',
      next_step: 'check_inbox',
      email_available: true,
      unavailable_message: null,
      reset_link_ttl_minutes: 30,
    }),
  )

  await page.route(/\/auth\/password-reset\/redeem$/, async (route) => {
    const body = route.request().postDataJSON() as {
      token: string
      new_password: string
    }
    if (body.token === 'expired-token') {
      return json(route, 410, {
        detail: { code: 'reset_link_expired', message: 'expired' },
      })
    }
    if (body.token === 'used-token') {
      return json(route, 410, {
        detail: { code: 'reset_link_used', message: 'used' },
      })
    }
    if (body.new_password === RESET_PASSWORD) {
      return json(route, 200, {
        status: 'completed',
        credential_version: 1,
        email_status: 'verified',
        email_verification_required: false,
        next_step: 'sign_in',
        message: 'Your password has been reset.',
        delivery: { outcome: 'sent', detail: null, delivery_id: 'd-1' },
      })
    }
    return json(route, 422, {
      detail: { code: 'weak_password', message: 'weak', reason: 'too short' },
    })
  })
}

test.describe('Password reset (mocked)', () => {
  test('full journey: request → confirmation → weak blocked → reset → signed out', async ({
    page,
  }) => {
    await setupPublic(page)

    // 1. Request a reset from the public entry point.
    await page.goto('/forgot-password')
    await expect(page.getByTestId('forgot-password-form')).toBeVisible()
    await page.getByTestId('forgot-email-input').locator('input').fill('user@e2e.test')
    await page.getByTestId('forgot-submit').click()

    // 2. Neutral confirmation (no per-address outcome leaked).
    await expect(page.getByTestId('forgot-confirmation')).toBeVisible()
    await expect(page.getByText('Check your email')).toBeVisible()

    // 3. Open the reset link carried by the (mock) email.
    await page.goto('/reset-password?token=e2e-reset-token')
    await expect(page.getByTestId('reset-password-form')).toBeVisible()

    // 4. A weak password is blocked before submission (client rule mirror).
    const newPw = page.getByTestId('reset-new-password').locator('input')
    const confirmPw = page.getByTestId('reset-confirm-password').locator('input')
    await newPw.fill('short')
    await confirmPw.fill('short')
    await expect(page.getByTestId('reset-submit')).toBeDisabled()

    // 5. A compliant password submits, and the reset succeeds.
    await newPw.fill(RESET_PASSWORD)
    await confirmPw.fill(RESET_PASSWORD)
    await expect(page.getByTestId('reset-submit')).toBeEnabled()
    await page.getByTestId('reset-submit').click()
    await expect(page.getByTestId('reset-password-success')).toBeVisible()

    // 6. The credential bump signed every session out: no local token remains.
    const stored = await page.evaluate(() => ({
      local: localStorage.getItem('access_token'),
      session: sessionStorage.getItem('access_token'),
    }))
    expect(stored.local).toBeNull()
    expect(stored.session).toBeNull()

    // 7. Continue to sign in (no auto sign-in).
    await page.getByTestId('reset-continue-to-sign-in').click()
    await expect(page).toHaveURL(/\/login$/)
  })

  test('expired link shows the reason panel with a new-link action', async ({
    page,
  }) => {
    await setupPublic(page)
    await page.goto('/reset-password?token=expired-token')
    await expect(page.getByTestId('reset-password-form')).toBeVisible()
    await page.getByTestId('reset-new-password').locator('input').fill(RESET_PASSWORD)
    await page
      .getByTestId('reset-confirm-password')
      .locator('input')
      .fill(RESET_PASSWORD)
    await page.getByTestId('reset-submit').click()
    await expect(page.getByTestId('reset-password-expired')).toBeVisible()
    await expect(page.getByTestId('reset-request-new-link')).toBeVisible()
  })

  test('used link shows the used panel (single-use)', async ({ page }) => {
    await setupPublic(page)
    await page.goto('/reset-password?token=used-token')
    await page.getByTestId('reset-new-password').locator('input').fill(RESET_PASSWORD)
    await page
      .getByTestId('reset-confirm-password')
      .locator('input')
      .fill(RESET_PASSWORD)
    await page.getByTestId('reset-submit').click()
    await expect(page.getByTestId('reset-password-used')).toBeVisible()
  })

  test('missing token renders the unusable panel', async ({ page }) => {
    await setupPublic(page)
    await page.goto('/reset-password')
    await expect(page.getByTestId('reset-password-invalid')).toBeVisible()
  })

  test('unverified account: reset succeeds but sign-in stays blocked with a verification route', async ({
    page,
  }) => {
    await setupPublic(page)

    // Multi-tenancy is on so the sign-in page renders the platform password
    // form for the follow-up attempt.
    await page.route(/\/auth\/tenant(\?.*)?$/, (route) =>
      json(route, 200, {
        multi_tenancy_enabled: true,
        tenant: {
          id: 'root-tenant',
          name: 'Root',
          slug: 'root',
          status: 'active',
          sign_in_ready: true,
        },
      }),
    )
    await page.route(/\/auth\/tenant-memberships(\?.*)?$/, (route) =>
      json(route, 200, { multi_tenancy_enabled: true, items: [] }),
    )

    // The reset completes — but a password reset never verifies the address.
    await page.route(/\/auth\/password-reset\/redeem$/, (route) =>
      json(route, 200, {
        status: 'completed',
        credential_version: 2,
        email_status: 'unverified',
        email_verification_required: true,
        next_step: 'verify_email',
        message: 'Your password has been reset.',
        delivery: { outcome: 'sent', detail: null, delivery_id: 'd-unverified' },
      }),
    )

    // The correct new password is still refused at sign-in admission.
    await page.route(/\/auth\/login-password$/, (route) =>
      json(route, 403, {
        detail: {
          code: 'email_not_verified',
          message: 'Verify your email',
          email: 'owner@e2e.test',
          next_step: 'verify_email',
          resend_available: true,
          retry_after_seconds: 0,
        },
      }),
    )
    await page.route(/\/auth\/verification\/resend$/, (route) =>
      json(route, 200, {
        status: 'acknowledged',
        message: 'Request received',
        email_available: true,
        email_status: 'working',
        outcome: 'unconfirmed',
        retry_after_seconds: 30,
        next_step: 'check_inbox',
      }),
    )

    // 1. Redeem the reset link for the unverified account.
    await page.goto('/reset-password?token=unverified-token')
    await page.getByTestId('reset-new-password').locator('input').fill(RESET_PASSWORD)
    await page
      .getByTestId('reset-confirm-password')
      .locator('input')
      .fill(RESET_PASSWORD)
    await page.getByTestId('reset-submit').click()

    // 2. Reset succeeds, but the verification block and a resend route are
    //    offered instead of a usable session.
    await expect(page.getByTestId('reset-password-success')).toBeVisible()
    await expect(page.getByTestId('reset-verification-required')).toBeVisible()
    await expect(
      page.getByText('Verify your email before you can sign in'),
    ).toBeVisible()
    await expect(page.getByTestId('reset-resend-verification')).toBeVisible()
    const afterReset = await page.evaluate(() => ({
      local: localStorage.getItem('access_token'),
      session: sessionStorage.getItem('access_token'),
    }))
    expect(afterReset.local).toBeNull()
    expect(afterReset.session).toBeNull()

    // 3. The offered resend works from the success surface.
    await page
      .getByTestId('reset-verify-email-input')
      .locator('input')
      .fill('owner@e2e.test')
    await page.getByTestId('reset-resend-verification').click()
    await expect(page.getByTestId('reset-resend-outcome')).toBeVisible()

    // 4. Continuing to sign in and using the new password is still refused.
    await page.getByTestId('reset-continue-to-sign-in').click()
    await expect(page).toHaveURL(/\/login$/)
    await page.getByTestId('login-email-input').locator('input').fill('owner@e2e.test')
    await page.getByLabel('Password', { exact: true }).fill(RESET_PASSWORD)
    await page.getByTestId('login-password-submit').click()

    await expect(page.getByTestId('email-not-verified-panel')).toBeVisible()
    await expect(
      page.getByText('Email not verified — sign-in is locked'),
    ).toBeVisible()
    await expect(
      page.getByText("Resetting your password won't unlock this"),
    ).toBeVisible()
    await expect(page.getByTestId('signin-open-check-email')).toBeVisible()
    const token = await page.evaluate(() => localStorage.getItem('access_token'))
    expect(token).toBeNull()

    // 5. The refusal panel's verification resend also works.
    await page.getByTestId('signin-resend-button').click()
    await expect(
      page.getByText('Request received — delivery not confirmed'),
    ).toBeVisible()
  })
})
