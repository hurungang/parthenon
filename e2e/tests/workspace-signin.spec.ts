import { expect, test, type Page } from '@playwright/test'
import { mockHealth, mockIdentityStatus, mockTelemetry } from './_helpers'

/**
 * Workspace sign-in UI:
 * - `/<workspace>/login` brands the workspace and offers a shareable link
 * - a multi-workspace account chooses after credentials, then enters
 * - an unknown workspace fails safe to a recovery state
 */

const WORKSPACE = {
  slug: 'acme',
  name: 'Acme Workspace',
  status: 'active',
  sign_in_ready: true,
}

const WORKSPACES = [
  {
    tenant_id: 't-acme',
    tenant_slug: 'acme',
    tenant_name: 'Acme Workspace',
    your_role: 'tenant_admin',
    is_default: true,
  },
  {
    tenant_id: 't-beta',
    tenant_slug: 'beta',
    tenant_name: 'Beta Workspace',
    your_role: 'member',
    is_default: false,
  },
]

async function setupPublicSurface(page: Page) {
  await mockHealth(page)
  await mockTelemetry(page)
  await mockIdentityStatus(page)
  await page.route(
    (url) => url.href.includes('/api/v1/system/super-admin/status'),
    (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ is_enabled: false }),
      }),
  )
  await page.route(
    (url) => url.href.includes('/api/v1/system/identity-providers'),
    (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ items: [] }),
      }),
  )
}

async function mockDiscovery(page: Page, tenant: object | null) {
  await page.route(
    (url) =>
      url.href.includes('/api/v1/auth/tenant') &&
      !url.href.includes('tenant-memberships'),
    (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ multi_tenancy_enabled: true, tenant }),
      }),
  )
}

test.describe('Workspace sign-in', () => {
  test('workspace address brands the login', async ({
    page,
  }) => {
    await setupPublicSurface(page)
    await mockDiscovery(page, WORKSPACE)

    await page.goto('/acme/login')

    await expect(page.getByTestId('workspace-login-name')).toContainText(
      'Acme Workspace',
    )
    // The platform-user form is offered directly; no share-link field.
    await expect(page.getByTestId('password-signin-form')).toBeVisible()
  })

  test('the plain login signs in directly and offers the workspace finder', async ({
    page,
  }) => {
    await setupPublicSurface(page)
    await mockDiscovery(page, null)

    await page.goto('/login')

    await expect(page.getByTestId('password-signin-form')).toBeVisible()
    await expect(page.getByTestId('workspace-login-name')).toHaveCount(0)
    await page.getByTestId('open-workspace-finder').click()
    await expect(page.getByTestId('workspace-finder-form')).toBeVisible()
  })

  test('a multi-workspace account chooses a workspace and enters it', async ({
    page,
  }) => {
    await setupPublicSurface(page)
    await mockDiscovery(page, WORKSPACE)

    await page.route('**/api/v1/auth/login-password', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          requires_workspace_selection: true,
          selection_token: 'selection-token-e2e',
          workspaces: WORKSPACES,
        }),
      }),
    )
    await page.route('**/api/v1/auth/select-workspace', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          access_token: 'e2e-workspace-token',
          token_type: 'bearer',
          tenant_id: 't-beta',
          tenant_slug: 'beta',
          tenant_name: 'Beta Workspace',
          your_role: 'member',
        }),
      }),
    )

    await page.goto('/acme/login')
    await expect(page.getByTestId('workspace-login-name')).toBeVisible()
    const emailInput = page.getByTestId('login-email-input').locator('input')
    await emailInput.fill('user@example.com')
    await expect(emailInput).toHaveValue('user@example.com')
    const passwordInput = page.locator('input[type="password"]').first()
    await passwordInput.fill('correct-horse')
    await expect(passwordInput).toHaveValue('correct-horse')
    await expect(page.getByTestId('login-password-submit')).toBeEnabled()
    await page.getByTestId('login-password-submit').click()

    await expect(page.getByTestId('workspace-chooser')).toBeVisible()
    await page.getByTestId('workspace-option-beta').click()

    await expect(page).toHaveURL(/\/dashboard/)
    const token = await page.evaluate(() =>
      localStorage.getItem('access_token'),
    )
    expect(token).toBe('e2e-workspace-token')
  })

  test('an unknown workspace address fails safe to recovery', async ({
    page,
  }) => {
    await setupPublicSurface(page)
    await mockDiscovery(page, null)

    await page.goto('/missing-workspace/login')

    await expect(page.getByTestId('workspace-recovery')).toBeVisible()
    await expect(
      page.getByTestId('workspace-recovery-signin-elsewhere'),
    ).toBeVisible()
  })
})
