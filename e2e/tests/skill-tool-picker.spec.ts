import { test, expect, type Page, type Route } from '@playwright/test'
import { standardSetup, mockApiCatchAllProxyAware } from './_helpers'

const SKILL_DETAIL = {
  id: 'sk-1',
  name: 'Ticket Triage',
  description: 'Triages support tickets',
  instructions: 'Use the support tools to triage tickets.',
  instructions_with_tools: '',
  is_active: true,
  is_system: false,
  tool_ids: ['t-api-disabled', 't-github'],
  tool_bindings: [
    {
      tool_id: 't-api-disabled',
      name: 'zendesk____delete_ticket',
      original_name: 'delete_ticket',
      server_slug: 'zendesk',
      server_name: 'Zendesk Support',
    },
    {
      tool_id: 't-github',
      name: 'github____create_issue',
      original_name: 'create_issue',
      server_slug: 'github',
      server_name: 'GitHub',
    },
  ],
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
}

const GITHUB_TOOL = {
  id: 't-github',
  server_id: 'srv-github',
  server_slug: 'github',
  server_name: 'GitHub',
  server_kind: 'mcp',
  server_status: 'active',
  availability: 'available',
  is_active: true,
  name: 'github____create_issue',
  original_name: 'create_issue',
  description: null,
  input_schema: {},
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
}

const ZENDESK_LIST_TOOL = {
  id: 't-api-list',
  server_id: 'srv-zendesk',
  server_slug: 'zendesk',
  server_name: 'Zendesk Support',
  server_kind: 'api',
  server_status: 'active',
  availability: 'available',
  is_active: true,
  name: 'zendesk____list_tickets',
  original_name: 'list_tickets',
  description: 'Lists support tickets',
  input_schema: {},
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
}

function zendeskDeleteTool(available: boolean) {
  return {
    id: 't-api-disabled',
    server_id: 'srv-zendesk',
    server_slug: 'zendesk',
    server_name: 'Zendesk Support',
    server_kind: 'api',
    server_status: 'active',
    availability: available ? 'available' : 'unavailable',
    is_active: available,
    name: 'zendesk____delete_ticket',
    original_name: 'delete_ticket',
    description: 'Deletes a ticket',
    input_schema: {},
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
  }
}

const SERVERS = [
  {
    id: 'srv-github',
    name: 'GitHub',
    slug: 'github',
    base_url: 'https://mcp.github.example',
    status: 'active',
  },
]

const API_INTEGRATIONS = [
  {
    id: 'srv-zendesk',
    name: 'Zendesk Support',
    slug: 'zendesk',
    description: 'Support tickets API',
    kind: 'api',
    status: 'active',
    active_version_number: 1,
    version_count: 1,
    exposed_count: 2,
    catalogue_count: 3,
    session_count: 1,
  },
]

async function installSkillPickerMocks(
  page: Page,
  getDeleteAvailable: () => boolean,
) {
  await page.route('**/api/v1/mcp/tools**', (route: Route) => {
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([
        GITHUB_TOOL,
        ZENDESK_LIST_TOOL,
        zendeskDeleteTool(getDeleteAvailable()),
      ]),
    })
  })
  await page.route('**/api/v1/mcp/servers**', (route: Route) => {
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(SERVERS),
    })
  })
  await page.route('**/api/v1/api-integrations**', (route: Route) => {
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(API_INTEGRATIONS),
    })
  })
  await page.route('**/api/v1/skills**', (route: Route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/skills')) {
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([SKILL_DETAIL]),
      })
      return
    }
    if (url.pathname.endsWith('/skills/sk-1')) {
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(SKILL_DETAIL),
      })
      return
    }
    if (url.pathname.endsWith('/skills/sk-1/roles')) {
      route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
      return
    }
    route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
  })
  await page.route('**/api/v1/agents/roles**', (route: Route) => {
    route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
  })
  await page.route('**/api/v1/agents/types**', (route: Route) => {
    route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
  })
}

async function openPicker(page: Page) {
  const row = page.locator('tbody tr').filter({ hasText: 'Ticket Triage' })
  await expect(row).toBeVisible()
  // Icon buttons: view (0), edit (1), delete (2)
  await row.locator('button').nth(1).click()
  await expect(page.getByRole('button', { name: 'Select Tools' })).toBeVisible()
  await page.getByRole('button', { name: 'Select Tools' }).click()
  const dialog = page.getByRole('dialog', { name: /Select Tools/ })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('zendesk____list_tickets')).toBeVisible()
  return dialog
}

test.describe('Skill tool picker — mocked flows', () => {
  test.beforeEach(async ({ page }) => {
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
  })

  test('search, owner filter, grouping, description toggle, bulk selection and unavailable bound tools', async ({
    page,
  }) => {
    test.setTimeout(60_000)
    await installSkillPickerMocks(page, () => false)
    await page.goto('/skills')
    const dialog = await openPicker(page)

    // ── Grouping & badges ────────────────────────────────────────────────
    await expect(dialog.getByText('Zendesk Support').first()).toBeVisible()
    await expect(dialog.getByText('GitHub').first()).toBeVisible()
    await expect(dialog.getByText('API', { exact: true })).toBeVisible()
    await expect(dialog.getByText('MCP', { exact: true })).toBeVisible()
    await expect(dialog.getByText('1 of 2 selected').first()).toBeVisible()
    await expect(dialog.getByText('1 of 1 selected').first()).toBeVisible()
    await expect(dialog.getByText('2 selected', { exact: true })).toBeVisible()
    await expect(dialog.getByText('2 tool(s) selected')).toBeVisible()

    // ── Unavailable bound reference is still visible, checked and disabled ─
    const unavailableCheckbox = dialog.getByRole('checkbox', {
      name: 'zendesk____delete_ticket',
    })
    await expect(unavailableCheckbox).toBeChecked()
    await expect(unavailableCheckbox).toBeDisabled()
    await expect(dialog.getByText('Unavailable', { exact: true }).first()).toBeVisible()
    await expect(
      dialog.getByText(
        'Bound tools that are unavailable in the active version stay visible read-only so bindings are never lost.',
      ),
    ).toBeVisible()

    // ── Description toggle does not change selection; hidden until opened ─
    await expect(dialog.getByText('Lists support tickets')).toHaveCount(0)
    const listCheckbox = dialog.getByRole('checkbox', { name: 'zendesk____list_tickets' })
    await expect(listCheckbox).not.toBeChecked()
    await dialog.getByTestId('skill-tool-help-t-api-list').click()
    await expect(dialog.getByText('Lists support tickets')).toBeVisible()
    await expect(listCheckbox).not.toBeChecked()
    await dialog.getByTestId('skill-tool-help-t-api-list').click()
    await expect(dialog.getByText('Lists support tickets')).toHaveCount(0)
    // A tool without a description has no reveal affordance.
    await expect(dialog.getByTestId('skill-tool-help-t-github')).toHaveCount(0)

    // ── Search across name and description ───────────────────────────────
    const search = dialog.getByPlaceholder('Search tools by name or description')
    await search.fill('support tickets')
    await expect(dialog.getByText('zendesk____list_tickets')).toBeVisible()
    await expect(dialog.getByText('github____create_issue')).toHaveCount(0)
    await search.fill('create_issue')
    await expect(dialog.getByText('github____create_issue')).toBeVisible()
    await expect(dialog.getByText('zendesk____list_tickets')).toHaveCount(0)
    await dialog.getByRole('button', { name: 'Clear filters' }).click()
    await expect(dialog.getByText('zendesk____list_tickets')).toBeVisible()
    await expect(dialog.getByText('github____create_issue')).toBeVisible()

    // ── Owner display-name filter + clear ────────────────────────────────
    const ownerFilter = dialog.getByLabel('Filter by source')
    await ownerFilter.click()
    await page.getByRole('option', { name: 'Zendesk Support' }).click()
    await expect(dialog.getByText('zendesk____list_tickets')).toBeVisible()
    await expect(dialog.getByText('github____create_issue')).toHaveCount(0)
    await dialog.getByRole('button', { name: 'Clear filters' }).click()
    await expect(dialog.getByText('github____create_issue')).toBeVisible()

    // ── Group bulk select / clear (locked unavailable entry is preserved) ─
    const zendeskHeader = dialog.getByText('Zendesk Support', { exact: true }).locator('..')
    await zendeskHeader.getByRole('button', { name: /Select all \(2\)/ }).click()
    await expect(listCheckbox).toBeChecked()
    await expect(unavailableCheckbox).toBeChecked()
    await expect(dialog.getByText('3 selected', { exact: true })).toBeVisible()
    await expect(dialog.getByText('3 tool(s) selected')).toBeVisible()

    await zendeskHeader.getByRole('button', { name: 'Clear', exact: true }).click()
    await expect(listCheckbox).not.toBeChecked()
    await expect(unavailableCheckbox).toBeChecked()
    await expect(dialog.getByText('2 selected', { exact: true })).toBeVisible()

    // Confirm selection persists in the editor's bound list (includes the unavailable binding).
    await dialog.getByRole('button', { name: 'Confirm Selection' }).click()
    await expect(page.getByRole('heading', { name: 'Bound Tools' })).toBeVisible()
  })

  test('availability refreshes after a version activation restores the operation', async ({
    page,
  }) => {
    test.setTimeout(60_000)
    let deleteAvailable = false
    await installSkillPickerMocks(page, () => deleteAvailable)
    await page.goto('/skills')

    // Initially unavailable: bound reference shown checked-disabled.
    let dialog = await openPicker(page)
    let deleteCheckbox = dialog.getByRole('checkbox', { name: 'zendesk____delete_ticket' })
    await expect(deleteCheckbox).toBeChecked()
    await expect(deleteCheckbox).toBeDisabled()
    await expect(dialog.getByText('Unavailable', { exact: true }).first()).toBeVisible()
    await dialog.getByRole('button', { name: 'Cancel' }).click()

    // Simulate activation/rollback restoring the active-version operation, then refresh.
    deleteAvailable = true
    await page.reload()
    dialog = await openPicker(page)
    await expect(dialog.getByText('zendesk____delete_ticket')).toBeVisible()
    deleteCheckbox = dialog.getByRole('checkbox', { name: 'zendesk____delete_ticket' })
    await expect(deleteCheckbox).toBeChecked()
    await expect(deleteCheckbox).toBeEnabled()
    await expect(dialog.getByText('Unavailable', { exact: true })).toHaveCount(0)
    // Existing binding remains intact after availability is restored.
    await expect(dialog.getByText('2 selected', { exact: true })).toBeVisible()
  })
})
