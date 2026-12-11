import { test, expect } from '@playwright/test'

/**
 * Health / smoke E2E tests.
 * Verifies the app loads and is structurally sound.
 */

test.describe('App Health', () => {
  test('app root loads and renders an HTML body', async ({ page }) => {
    await page.goto('/')
    await page.waitForLoadState('load')
    // The SPA paints a boot-time spinner (no text) while it resolves identity
    // provider state; wait for that to drain so "body" is the real page, not
    // an empty shell.
    await expect(page.locator('[role="progressbar"]')).toHaveCount(0)
    await expect(page.locator('body')).not.toBeEmpty()
  })

  test('app renders a root element', async ({ page }) => {
    await page.goto('/')
    // The Vite React app mounts into #root
    await expect(page.locator('#root')).toBeAttached()
  })

  test('no unhandled JavaScript errors on load', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (err) => errors.push(err.message))

    await page.goto('/')
    await page.waitForLoadState('load')
    // App must have mounted before we judge the collected page errors.
    await expect(page.locator('#root > *').first()).toBeVisible()

    // Filter out known benign errors (ResizeObserver, etc.)
    const fatal = errors.filter(
      (e) => !e.includes('ResizeObserver') && !e.includes('Non-Error promise rejection')
    )
    expect(fatal).toHaveLength(0)
  })

  test('page title is set', async ({ page }) => {
    await page.goto('/')
    const title = await page.title()
    expect(title.length).toBeGreaterThan(0)
  })

  test('navigating to unknown path renders something', async ({ page }) => {
    await page.goto('/this-path-does-not-exist')
    await page.waitForLoadState('load')
    await expect(page.locator('body')).not.toBeEmpty()
  })
})
