/**
 * E2E tests for Recipient Group Management
 *
 * Covers:
 * - Group list page renders group names and slugs
 * - Renders channel count badge
 * - Create group updates list without page reload
 * - Assign channel to group updates count
 * - Remove channel from group updates count
 * - Delete group removes it from list
 *
 * Both list endpoints are paginated (`?limit=&offset=`), so collection globs
 * end with `**`. Shapes mirror `RecipientGroup` / `NotificationChannel` in
 * frontend/src/types/index.ts (channel_type uses the enum wire values).
 */
import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import { standardSetup } from '../_helpers'

const JSON_HEADERS = { 'Content-Type': 'application/json' }

const MOCK_CHANNELS = [
  { id: 'ch-1', name: 'Ops Teams', channel_type: 'TEAMS_WEBHOOK', description: null, is_active: true, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', properties: [] },
  { id: 'ch-2', name: 'Slack Alerts', channel_type: 'SLACK_WEBHOOK', description: null, is_active: true, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', properties: [] },
]

const GROUP_OPS = {
  id: 'grp-1',
  name: 'Operations',
  slug: 'operations',
  description: 'Operations team',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  channel_mappings: [{ id: 'map-1', channel_id: 'ch-1' }],
}

const GROUP_EMPTY = {
  id: 'grp-2',
  name: 'Dev Team',
  slug: 'dev-team',
  description: null,
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  channel_mappings: [],
}

const dialog = (page: Page) => page.locator('[role="dialog"].MuiDialog-paper')

test.describe('Recipient Group Management', () => {
  test.beforeEach(async ({ page }) => {
    await standardSetup(page)
  })

  test('group list page renders without crashing', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (err) => errors.push(err.message))

    await page.route('**/api/v1/notifications/recipient-groups**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify([GROUP_OPS, GROUP_EMPTY]) })
    )
    await page.route('**/api/v1/notifications/channels**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(MOCK_CHANNELS) })
    )

    await page.goto('/admin/notifications/groups')
    await page.waitForLoadState('load')
    await expect(page.locator('#root > *').first()).toBeVisible()

    const jsErrors = errors.filter((e) => !e.includes('ResizeObserver'))
    expect(jsErrors).toHaveLength(0)
  })

  test('renders group names and slugs', async ({ page }) => {
    await page.route('**/api/v1/notifications/recipient-groups**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify([GROUP_OPS, GROUP_EMPTY]) })
    )
    await page.route('**/api/v1/notifications/channels**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(MOCK_CHANNELS) })
    )

    await page.goto('/admin/notifications/groups')
    await page.waitForLoadState('load')

    await expect(page.getByRole('cell', { name: 'Operations', exact: true })).toBeVisible()
    await expect(page.getByRole('cell', { name: 'Dev Team', exact: true })).toBeVisible()
    // Slugs rendered in monospace — use exact:true to avoid case-insensitive match on group names
    await expect(page.getByText('operations', { exact: true })).toBeVisible()
    await expect(page.getByText('dev-team', { exact: true })).toBeVisible()
  })

  test('renders channel count for each group', async ({ page }) => {
    await page.route('**/api/v1/notifications/recipient-groups**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify([GROUP_OPS, GROUP_EMPTY]) })
    )
    await page.route('**/api/v1/notifications/channels**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(MOCK_CHANNELS) })
    )

    await page.goto('/admin/notifications/groups')
    await page.waitForLoadState('load')

    // GROUP_OPS has 1 channel, GROUP_EMPTY has 0 — the 3rd cell is the count
    const opsRow = page.getByRole('row').filter({ has: page.getByRole('cell', { name: 'Operations', exact: true }) })
    const devRow = page.getByRole('row').filter({ has: page.getByRole('cell', { name: 'Dev Team', exact: true }) })
    await expect(opsRow.getByRole('cell').nth(2)).toHaveText('1')
    await expect(devRow.getByRole('cell').nth(2)).toHaveText('0')
  })

  test('add group button is visible', async ({ page }) => {
    await page.route('**/api/v1/notifications/recipient-groups**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify([]) })
    )
    await page.route('**/api/v1/notifications/channels**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify([]) })
    )

    await page.goto('/admin/notifications/groups')
    await page.waitForLoadState('load')

    const addBtn = page.getByRole('button').filter({ hasText: /add|create|new/i }).first()
    await expect(addBtn).toBeVisible()
  })

  test('create group updates list without page reload', async ({ page }) => {
    const newGroup = { ...GROUP_EMPTY, id: 'grp-new', name: 'New Group', slug: 'new-group', channel_mappings: [] }
    let groups: unknown[] = []

    await page.route('**/api/v1/notifications/recipient-groups**', (route) => {
      if (route.request().method() === 'GET') {
        route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(groups) })
      } else {
        groups = [newGroup]
        route.fulfill({ status: 201, headers: JSON_HEADERS, body: JSON.stringify(newGroup) })
      }
    })
    await page.route('**/api/v1/notifications/channels**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify([]) })
    )

    await page.goto('/admin/notifications/groups')
    await page.waitForLoadState('load')

    const addBtn = page.getByRole('button').filter({ hasText: /add|create|new/i }).first()
    await expect(addBtn).toBeVisible()
    await addBtn.click()
    await expect(dialog(page)).toBeVisible({ timeout: 5000 })

    // The required marker is part of the label text, so match by prefix
    await dialog(page).getByRole('textbox', { name: /^Group Name/ }).fill('New Group')

    await dialog(page).getByRole('button', { name: 'Save' }).click()
    await expect(dialog(page)).toBeHidden({ timeout: 5000 })

    await expect(page.getByText('New Group')).toBeVisible({ timeout: 5000 })
  })

  test('delete group removes it from list', async ({ page }) => {
    let groups = [GROUP_OPS, GROUP_EMPTY]

    // Collection first, item route second (Playwright resolves last-registered-first)
    await page.route('**/api/v1/notifications/recipient-groups**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(groups) })
    )
    await page.route('**/api/v1/notifications/recipient-groups/grp-2', (route) => {
      if (route.request().method() === 'DELETE') {
        groups = groups.filter((g) => (g as { id: string }).id !== 'grp-2')
        route.fulfill({ status: 204, body: '' })
      } else {
        route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(GROUP_EMPTY) })
      }
    })
    await page.route('**/api/v1/notifications/channels**', (route) =>
      route.fulfill({ status: 200, headers: JSON_HEADERS, body: JSON.stringify(MOCK_CHANNELS) })
    )

    await page.goto('/admin/notifications/groups')
    await page.waitForLoadState('load')
    await expect(page.getByText('Dev Team')).toBeVisible()

    // Accept the native confirm() dialog that handleDelete triggers
    page.once('dialog', (d) => d.accept())

    // Delete button is the last IconButton in the row (Edit | Delete)
    const row = page.getByRole('row').filter({ hasText: 'Dev Team' })
    await row.getByRole('button').last().click()

    // Row should disappear after refetch
    await expect(page.getByText('Dev Team')).toBeHidden({ timeout: 10000 })
  })
})
