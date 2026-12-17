import { test, expect, type Page } from '@playwright/test'
import { standardSetup, mockApiCatchAllProxyAware } from './_helpers'
import {
  addMockIntegration,
  addMockSession,
  addMockVersion,
  createApiIntegrationState,
  installApiIntegrationsMock,
  type ApiIntegrationsMockState,
  type MockIntegration,
} from './_apiIntegrationsMock'

const SPEC_V1 = JSON.stringify({
  openapi: '3.0.0',
  info: { title: 'Zendesk API', version: '1.0.0' },
  servers: [{ url: 'https://api.zendesk.com' }],
  paths: {
    '/tickets': {
      get: {
        operationId: 'listTickets',
        summary: 'List tickets',
        description: 'List support tickets',
      },
      post: { operationId: 'createTicket', summary: 'Create ticket' },
    },
    '/keep': { get: { operationId: 'keepOp', summary: 'Kept operation' } },
    '/old': { get: { operationId: 'oldOp', summary: 'Old operation' } },
  },
})

const SPEC_V2 = JSON.stringify({
  openapi: '3.0.0',
  info: { title: 'Zendesk API', version: '2.0.0' },
  servers: [{ url: 'https://api.zendesk.com/v2' }],
  paths: {
    '/tickets': {
      post: { operationId: 'createTicket', summary: 'Create ticket' },
    },
    '/tickets-v2': {
      get: {
        operationId: 'listTickets',
        summary: 'List tickets',
        description: 'List support tickets',
      },
    },
    '/keep': { get: { operationId: 'keepOp', summary: 'Kept operation' } },
    '/pets': {
      post: {
        operationId: 'newOp',
        summary: 'Create pet',
        description: 'Create a pet',
      },
    },
  },
})

const CREATE_SPEC = JSON.stringify({
  openapi: '3.0.0',
  info: { title: 'Zendesk API', version: '1.0.0' },
  servers: [{ url: 'https://api.zendesk.com' }],
  paths: {
    '/tickets': {
      get: {
        operationId: 'listTickets',
        summary: 'List tickets',
        description: 'List support tickets',
      },
      post: { operationId: 'createTicket', summary: 'Create ticket' },
    },
    '/tickets/{id}': {
      get: {
        operationId: 'getTicket',
        summary: 'Get ticket',
        description: 'Get one ticket',
      },
    },
  },
})

async function setup(page: Page, state: ApiIntegrationsMockState) {
  await mockApiCatchAllProxyAware(page)
  await standardSetup(page)
  await installApiIntegrationsMock(page, state)
}

function seedActiveIntegration(
  state: ApiIntegrationsMockState,
  options: { withSession?: boolean } = {},
): MockIntegration {
  const integration = addMockIntegration(state, {
    name: 'Zendesk Support',
    slug: 'zendesk',
    description: 'Support tickets API',
    status: 'active',
  })
  const version = addMockVersion(state, integration, {
    versionNumber: 1,
    status: 'active',
    spec_title: 'Zendesk API',
    spec_version: '1.0.0',
    base_url: 'https://api.zendesk.com',
    operations: [
      {
        operation_key: 'listTickets',
        operation_id: 'listTickets',
        method: 'get',
        path: '/tickets',
        summary: 'List tickets',
        api_description: 'List support tickets',
        tool_name: 'zendesk____listTickets',
        is_selected: true,
        skill_binding_count: 2,
      },
      {
        operation_key: 'createTicket',
        operation_id: 'createTicket',
        method: 'post',
        path: '/tickets',
        summary: 'Create ticket',
        tool_name: 'zendesk____createTicket',
        is_selected: false,
      },
      {
        operation_key: 'getTicket',
        operation_id: 'getTicket',
        method: 'get',
        path: '/tickets/{id}',
        summary: 'Get ticket',
        api_description: 'Get one ticket',
        tool_name: 'zendesk____getTicket',
        is_selected: true,
      },
    ],
  })
  integration.active_version_id = version.id
  integration.status = 'active'
  if (options.withSession) {
    addMockSession(integration, { name: 'Production', auth_type: 'api_key' }, state)
  }
  return integration
}

function rowFor(page: Page, name: string) {
  return page.locator('tbody tr').filter({ hasText: name })
}

test.describe('API Integrations — mocked flows', () => {
  test('lists integrations with counts, status chips and active-version indicators', async ({
    page,
  }) => {
    const state = createApiIntegrationState()
    seedActiveIntegration(state, { withSession: true })
    const draft = addMockIntegration(state, {
      name: 'Inventory API',
      slug: 'inventory',
      status: 'draft',
    })
    addMockVersion(state, draft, {
      versionNumber: 1,
      status: 'draft',
      operations: [
        { operation_key: 'listStock', summary: 'List stock' },
        { operation_key: 'updateStock', summary: 'Update stock' },
      ],
    })
    await setup(page, state)

    await page.goto('/api-integrations')
    await expect(page.getByText('Zendesk Support')).toBeVisible()
    await expect(page.getByText('Inventory API')).toBeVisible()
    await expect(page.getByText('2 integration(s) · 1 active · 1 draft')).toBeVisible()
    await expect(page.getByText('Version 1 active')).toBeVisible()
    await expect(page.getByText('Draft · no active version')).toBeVisible()
    await expect(page.getByText('2 of 3 in catalogue')).toBeVisible()
    await expect(page.getByText(/0 selected · 2 in catalogue/).first()).toBeVisible()

    const activeRow = rowFor(page, 'Zendesk Support')
    await expect(activeRow.getByText('Active', { exact: true })).toBeVisible()
    await expect(activeRow.getByRole('button', { name: 'Operations & versions' })).toBeVisible()
    await expect(
      activeRow.getByRole('button', { name: 'Upgrade specification — new version' }),
    ).toBeVisible()
  })

  test('permission denial shows the structured PermissionDeniedAlert on the list page', async ({
    page,
  }) => {
    const state = createApiIntegrationState()
    seedActiveIntegration(state)
    state.forbid = true
    await setup(page, state)

    await page.goto('/api-integrations')
    await expect(page.getByText('Permission Denied:')).toBeVisible()
    await expect(page.getByText(/integration::api_integration/)).toBeVisible()
    await expect(page.getByText('Zendesk Support')).toHaveCount(0)
  })

  test('create → initial import → curate → sessions → activate', async ({ page }) => {
    test.setTimeout(90_000)
    const state = createApiIntegrationState()
    await setup(page, state)

    await page.goto('/api-integrations')
    await page.getByRole('button', { name: 'Create API Integration' }).first().click()
    await expect(page.getByText('Basic information')).toBeVisible()

    await page.getByLabel(/^Name/).fill('Zendesk Support')
    await page.getByLabel('Description').fill('Support tickets API')
    await expect(page.getByLabel(/^Slug/)).toHaveValue('zendesk-support')
    await expect(page.getByText(/Tool names: zendesk-support____<operation>/)).toBeVisible()
    await page.getByRole('button', { name: 'Next' }).click()
    await expect(page.getByRole('heading', { name: 'Import API specification' })).toBeVisible()

    await page.getByLabel('Specification document').fill(CREATE_SPEC)
    await page.getByRole('button', { name: 'Import Specification', exact: true }).click()
    await expect(page.getByText('Specification imported as version 1')).toBeVisible()
    await expect(page.getByText('Zendesk API')).toBeVisible()
    await expect(page.getByText('3 operation(s) found')).toBeVisible()
    await expect(page.getByText('https://api.zendesk.com')).toBeVisible()
    await page.getByRole('button', { name: 'Next' }).click()

    // Full catalogue of the imported version
    await expect(
      page.getByPlaceholder('Search operations by name, path or operation ID'),
    ).toBeVisible()
    await expect(page.getByText('0 exposed · 3 hidden · 3 in catalogue')).toBeVisible()
    await page.getByRole('checkbox', { name: 'Expose List tickets' }).click()
    await expect(page.getByText('1 exposed · 2 hidden · 3 in catalogue')).toBeVisible()
    await page.getByLabel('Tool description (shown to agents)').first().fill('Curated list tickets')
    await expect(page.getByText('Effective description: Curated list tickets')).toBeVisible()
    // Next persists in-place curation (no duplicate Save curation action) and advances.
    await page.getByRole('button', { name: 'Next' }).click()
    expect(state.integrations[0].versions).toHaveLength(1)

    // Sessions step — create a session (default auth is Bearer token)
    await expect(page.getByRole('heading', { name: 'Sessions' })).toBeVisible()
    await page.getByRole('button', { name: 'Add Session' }).click()
    const sessionDialog = page.getByRole('dialog')
    await sessionDialog.getByLabel(/Session name/).fill('Production')
    await sessionDialog.getByLabel(/Bearer token/).fill('super-secret-token')
    await sessionDialog.getByRole('button', { name: 'Add Session' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.getByText('Production')).toBeVisible()
    await expect(page.getByText('1 session(s) configured')).toBeVisible()
    await expect(page.getByText('super-secret-token')).toHaveCount(0)
    await page.getByRole('button', { name: 'Next' }).click()

    // Review & finish → activate with confirmation
    await expect(page.getByRole('heading', { name: 'Review & finish' })).toBeVisible()
    await expect(page.getByText('3 imported · 1 selected')).toBeVisible()
    await expect(page.getByText('Curated list tickets')).toBeVisible()
    await page.getByRole('button', { name: 'Activate Integration' }).click()
    const activationDialog = page.getByRole('dialog', { name: /Activate integration\?/ })
    await expect(activationDialog).toBeVisible()
    await activationDialog.getByRole('button', { name: 'About activation' }).click()
    await expect(
      page.getByText(
        'Activating makes this integration’s exposed operations live for skills and agents. Existing skill bindings and permission grants are preserved; sessions are shared and unchanged.',
      ),
    ).toBeVisible()
    await page.keyboard.press('Escape')
    await activationDialog.getByRole('button', { name: 'Activate Integration' }).click()

    await page.waitForURL((url) => url.pathname === '/api-integrations')
    await expect(rowFor(page, 'Zendesk Support')).toBeVisible()
    await expect(page.getByText('Version 1 active')).toBeVisible()
    await expect(page.getByText('1 of 3 in catalogue')).toBeVisible()
    await expect(
      page.locator('tbody tr').filter({ hasText: 'Zendesk Support' }).getByText('1', { exact: true }),
    ).toBeVisible()

    // Backend state verification
    expect(state.integrations).toHaveLength(1)
    const created = state.integrations[0]
    expect(created.status).toBe('active')
    expect(created.sessions).toHaveLength(1)
    expect(created.sessions[0].name).toBe('Production')
    expect(created.sessions[0].credentials_configured).toBe(true)
    const activeVersion = created.versions.find((v) => v.id === created.active_version_id)!
    expect(activeVersion.version_number).toBe(1)
    expect(activeVersion.operations.find((op) => op.operation_key === 'listTickets')?.is_selected).toBe(
      true,
    )
    expect(activeVersion.operations.find((op) => op.operation_key === 'listTickets')?.curated_description).toBe(
      'Curated list tickets',
    )
  })

  test('operation catalogue toggles exposure in place without creating a version and reports preserved bindings', async ({
    page,
  }) => {
    const state = createApiIntegrationState()
    const integration = seedActiveIntegration(state)
    await setup(page, state)

    await page.goto('/api-integrations')
    const row = rowFor(page, 'Zendesk Support')
    await row.getByRole('button', { name: 'Operations & versions' }).click()
    const dialog = page.getByRole('dialog').filter({ hasText: 'Operation catalogue' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByText('3 in version 1 · 2 exposed · 1 hidden')).toBeVisible()
    await expect(dialog.getByText('Bound by 2 skill(s)')).toBeVisible()

    // Enable a stored hidden operation in place — immediate availability, no new version.
    await dialog.getByRole('checkbox', { name: 'Expose Create ticket' }).click()
    await expect(
      dialog.getByText(
        'Exposed "Create ticket" — zendesk____createTicket is now available to skills and agents.',
      ),
    ).toBeVisible()
    await expect(dialog.getByText('3 in version 1 · 3 exposed · 0 hidden')).toBeVisible()
    expect(integration.versions).toHaveLength(1)
    await expect(dialog.locator('tbody tr')).toHaveCount(1)

    // Disable an exposed operation — bindings/grants preserved notice.
    await dialog.getByRole('checkbox', { name: 'Hide List tickets' }).click()
    await expect(
      dialog.getByText(/Hidden "List tickets".*2 skill binding\(s\) and permission grant\(s\) preserved\./),
    ).toBeVisible()
    await expect(dialog.getByText('3 in version 1 · 2 exposed · 1 hidden')).toBeVisible()
    expect(integration.versions).toHaveLength(1)
    expect(integration.versions[0].version_number).toBe(1)
    const hidden = integration.versions[0].operations.find((op) => op.operation_key === 'listTickets')
    expect(hidden?.is_selected).toBe(false)
    expect(hidden?.skill_binding_count).toBe(2)
    expect(hidden?.tool_name).toBe('zendesk____listTickets')

    await dialog.getByRole('button', { name: 'Done' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
  })

  test('tests an operation from the catalogue using a session and shows the result', async ({
    page,
  }) => {
    const state = createApiIntegrationState()
    seedActiveIntegration(state, { withSession: true })
    await setup(page, state)

    await page.goto('/api-integrations')
    await rowFor(page, 'Zendesk Support')
      .getByRole('button', { name: 'Operations & versions' })
      .click()
    const dialog = page.getByRole('dialog').filter({ hasText: 'Operation catalogue' })
    await expect(dialog).toBeVisible()

    await dialog.getByRole('button', { name: 'Test tool' }).first().click()
    const testDialog = page.getByRole('dialog', { name: /Test tool: zendesk____listTickets/ })
    await expect(testDialog).toBeVisible()

    // The default session is preselected automatically.
    const runButton = testDialog.getByRole('button', { name: 'Test Tool' })
    await expect(runButton).toBeEnabled()
    await runButton.click()

    const resultDialog = page.getByRole('dialog', { name: 'Test result' })
    await expect(resultDialog).toBeVisible()
    await expect(resultDialog.getByText('Tool invocation successful')).toBeVisible()
    await expect(resultDialog.getByText(/"ok": true/)).toBeVisible()
    await expect(resultDialog.getByText(/"tool": "listTickets"/)).toBeVisible()
  })

  test('upgrade compare → save new version → Not now → activate v2 → rollback to v1', async ({
    page,
  }) => {
    test.setTimeout(90_000)
    const state = createApiIntegrationState()
    const integration = addMockIntegration(state, {
      name: 'Zendesk Support',
      slug: 'zendesk',
      status: 'active',
    })
    const v1 = addMockVersion(state, integration, {
      versionNumber: 1,
      status: 'active',
      spec_title: 'Zendesk API',
      spec_version: '1.0.0',
      base_url: 'https://api.zendesk.com',
      spec: SPEC_V1,
      selectKeys: ['listTickets', 'keepOp'],
      curatedDescriptions: { listTickets: 'Curated list tickets' },
      skillBindingCounts: { listTickets: 1 },
    })
    integration.active_version_id = v1.id
    integration.status = 'active'
    await setup(page, state)

    await page.goto('/api-integrations')
    await rowFor(page, 'Zendesk Support')
      .getByRole('button', { name: 'Upgrade specification — new version' })
      .click()
    await expect(page.getByText(/Current: Zendesk API v1\.0\.0/)).toBeVisible()

    await page.getByLabel('OpenAPI specification').fill(SPEC_V2)
    await page.getByRole('button', { name: 'Compare & continue' }).click()

    // Concise changed-only list
    await expect(page.getByRole('heading', { name: 'Changed operations' })).toBeVisible()
    await expect(page.getByText('1 added')).toBeVisible()
    await expect(page.getByText('1 removed')).toBeVisible()
    await expect(page.getByText('1 modified')).toBeVisible()
    await expect(page.getByText('Path changed')).toBeVisible()
    await expect(page.getByText('New operation')).toBeVisible()
    await expect(page.getByText('Not in new specification')).toBeVisible()
    await expect(page.getByText('Old operation')).toBeVisible()
    await expect(page.getByText('1 added')).toBeVisible()

    // Added operation defaults unexposed.
    await expect(page.getByRole('checkbox', { name: 'Expose Create pet' })).not.toBeChecked()

    await page.getByRole('button', { name: 'Save Upgrade' }).click()
    const prompt = page.getByRole('dialog', { name: /Activate version 2\?/ })
    await expect(prompt).toBeVisible()
    await expect(prompt.getByText('2 exposed / 4')).toBeVisible()
    await prompt.getByRole('button', { name: 'About activation' }).click()
    await expect(
      page.getByText(
        'Activating makes this version’s exposed operations live for skills and agents. Existing skill bindings and permission grants are preserved; sessions are shared and unchanged.',
      ),
    ).toBeVisible()
    await page.keyboard.press('Escape')

    // Decline: new version saved as draft; active remains version 1.
    await prompt.locator('button').filter({ hasText: 'Not now' }).click()
    await expect(
      page.getByText('Version 2 saved as Draft. Version 1 remains active.'),
    ).toBeVisible()
    expect(integration.active_version_id).toBe(v1.id)
    const savedV2 = integration.versions.find((v) => v.version_number === 2)!
    expect(savedV2.status).toBe('draft')
    expect(savedV2.base_version_id).toBe(v1.id)
    expect(
      savedV2.operations.find((op) => op.operation_key === 'newOp')?.is_selected,
    ).toBe(false)
    expect(
      savedV2.operations.find((op) => op.operation_key === 'listTickets')?.curated_description,
    ).toBe('Curated list tickets')
    await expect(page.getByText(/Current: Zendesk API v1\.0\.0/)).toBeVisible()

    // Return to list and verify active is still version 1.
    await page.getByRole('button', { name: /← API Integrations/ }).click()
    await page.waitForURL((url) => url.pathname === '/api-integrations')
    await expect(page.getByText('Version 1 active')).toBeVisible()

    // Open the catalogue & versions dialog, activate v2 explicitly.
    await rowFor(page, 'Zendesk Support')
      .getByRole('button', { name: 'Operations & versions' })
      .click()
    const dialog = page.getByRole('dialog').filter({ hasText: 'Operation catalogue' })
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('tbody tr')).toHaveCount(2)
    const v2Row = dialog.locator('tbody tr').filter({ hasText: 'v2' })
    await expect(v2Row.getByText('Draft')).toBeVisible()
    await v2Row.getByRole('button', { name: 'Activate' }).click()
    const activatePrompt = page.getByRole('dialog', { name: /Activate version 2\?/ })
    await expect(activatePrompt).toBeVisible()
    await activatePrompt.getByRole('button', { name: 'Activate version' }).click()
    await expect(
      dialog.getByText('Version 2 activated — its 2 exposed operation(s) are live.'),
    ).toBeVisible()
    expect(integration.active_version_id).toBe(savedV2.id)
    await expect(dialog.locator('tbody tr').filter({ hasText: 'v2' }).getByText('Active')).toBeVisible()

    // Rollback: activate earlier version 1.
    const v1Row = dialog.locator('tbody tr').filter({ hasText: 'v1' })
    await v1Row.getByRole('button', { name: 'Activate' }).click()
    const rollbackPrompt = page.getByRole('dialog', { name: /Activate version 1\?/ })
    await expect(rollbackPrompt).toBeVisible()
    await rollbackPrompt.getByRole('button', { name: 'Activate version' }).click()
    await expect(
      dialog.getByText('Version 1 activated — its 2 exposed operation(s) are live.'),
    ).toBeVisible()
    expect(integration.active_version_id).toBe(v1.id)
    expect(integration.versions).toHaveLength(2)
    await expect(dialog.locator('tbody tr').filter({ hasText: 'v1' }).getByText('Active')).toBeVisible()
    await expect(dialog.locator('tbody tr').filter({ hasText: 'v2' }).getByText('Inactive')).toBeVisible()
  })

  test('invalid specification is rejected and no-change upgrade creates nothing', async ({ page }) => {
    const state = createApiIntegrationState()
    const integration = addMockIntegration(state, {
      name: 'Zendesk Support',
      slug: 'zendesk',
      status: 'active',
    })
    const v1 = addMockVersion(state, integration, {
      versionNumber: 1,
      status: 'active',
      spec_title: 'Zendesk API',
      spec_version: '1.0.0',
      base_url: 'https://api.zendesk.com',
      spec: SPEC_V1,
      selectKeys: ['listTickets'],
    })
    integration.active_version_id = v1.id
    await setup(page, state)

    await page.goto('/api-integrations/int-1/upgrade')
    await expect(page.getByText(/Current: Zendesk API v1\.0\.0/)).toBeVisible()

    // Swagger 2.0 rejected — current version unchanged, no candidate created.
    await page
      .getByLabel('OpenAPI specification')
      .fill('{"swagger":"2.0","info":{"title":"Old","version":"1.0.0"}}')
    await page.getByRole('button', { name: 'Compare & continue' }).click()
    await expect(
      page.getByText('Specification rejected — the current version is unchanged'),
    ).toBeVisible()
    await expect(page.getByText(/Swagger 2\.0 is not supported/)).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Changed operations' })).toHaveCount(0)
    expect(integration.versions).toHaveLength(1)
    expect(integration.active_version_id).toBe(v1.id)

    // Identical spec → no changes: stay on the source step, no version-2 editor.
    await page.getByLabel('OpenAPI specification').fill(SPEC_V1)
    await page.getByRole('button', { name: 'Compare & continue' }).click()
    await expect(page.getByText('No changes — no new version was created').first()).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Changed operations' })).toHaveCount(0)
    await expect(page.getByText('Operations for version 2')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Save Upgrade' })).toHaveCount(0)
    await expect(page.getByLabel('OpenAPI specification')).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(integration.versions).toHaveLength(1)
    expect(integration.versions[0].version_number).toBe(1)
  })

  test('editing an active integration updates the current version in place and never replaces the spec', async ({
    page,
  }) => {
    test.setTimeout(60_000)
    const state = createApiIntegrationState()
    const integration = addMockIntegration(state, {
      name: 'Zendesk Support',
      slug: 'zendesk',
      status: 'active',
    })
    const v1 = addMockVersion(state, integration, {
      versionNumber: 1,
      status: 'active',
      spec_title: 'Zendesk API',
      spec_version: '1.0.0',
      base_url: 'https://api.zendesk.com',
      spec: SPEC_V1,
      selectKeys: ['listTickets'],
    })
    integration.active_version_id = v1.id
    await setup(page, state)

    await page.goto('/api-integrations')
    await rowFor(page, 'Zendesk Support')
      .getByRole('button', { name: 'Edit integration' })
      .click()
    await expect(page.getByRole('heading', { name: 'Edit API Integration' })).toBeVisible()
    await expect(page.getByLabel(/^Name/)).toHaveValue('Zendesk Support')
    await expect(page.getByLabel(/^Slug/)).toBeDisabled()
    await page.getByLabel(/^Name/).fill('Zendesk Support Updated')

    // Step 2 is a read-only snapshot with an Upgrade entry — no spec overwrite.
    await page.getByRole('button', { name: /Import specification/ }).click()
    await expect(page.getByRole('heading', { name: 'API specification' })).toBeVisible()
    await expect(page.getByText('Version 1')).toBeVisible()
    await expect(page.getByText('Zendesk API')).toBeVisible()
    await expect(page.getByText('https://api.zendesk.com')).toBeVisible()
    await expect(page.getByLabel('Specification document')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Import Specification', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Upgrade specification →' })).toBeVisible()

    // Toggle curation in place, then Save Changes.
    await page.getByRole('button', { name: /Select operations/ }).click()
    await expect(
      page.getByPlaceholder('Search operations by name, path or operation ID'),
    ).toBeVisible()
    await page.getByRole('checkbox', { name: 'Expose Create ticket' }).click()
    await expect(page.getByText('2 exposed · 2 hidden · 4 in catalogue')).toBeVisible()
    await page.getByRole('button', { name: /Review & finish/ }).click()
    await expect(page.getByRole('heading', { name: 'Review & finish' })).toBeVisible()
    await page.getByRole('button', { name: 'About review and activation' }).click()
    await expect(page.getByText(/Saving updates the current version in place/)).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Save Changes' }).click()

    await page.waitForURL((url) => url.pathname === '/api-integrations')
    await expect(rowFor(page, 'Zendesk Support Updated')).toBeVisible()
    await expect(page.getByText('2 of 4 in catalogue')).toBeVisible()
    // No new version was created; active status untouched.
    expect(integration.versions).toHaveLength(1)
    expect(integration.versions[0].version_number).toBe(1)
    expect(integration.versions[0].status).toBe('active')
    expect(integration.status).toBe('active')
    expect(integration.name).toBe('Zendesk Support Updated')
    expect(
      integration.versions[0].operations.find((op) => op.operation_key === 'createTicket')
        ?.is_selected,
    ).toBe(true)
  })

  test('deletes an integration with an impact warning and refreshes the list', async ({ page }) => {
    const state = createApiIntegrationState()
    seedActiveIntegration(state, { withSession: true })
    await setup(page, state)

    await page.goto('/api-integrations')
    await expect(page.getByText('Zendesk Support')).toBeVisible()
    await rowFor(page, 'Zendesk Support')
      .getByRole('button', { name: 'Delete integration' })
      .click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText('Delete API integration?')).toBeVisible()
    await expect(dialog.getByText(/Its 2 exposed tool\(s\) will be removed/)).toBeVisible()
    await expect(dialog.getByText(/Its 1 session\(s\) and stored credentials will be deleted\./)).toBeVisible()
    await expect(
      dialog.getByText('After deletion, the slug zendesk can be reused for a new integration.'),
    ).toBeVisible()
    await dialog.getByRole('button', { name: 'Delete integration' }).click()

    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.getByText('Zendesk Support')).toHaveCount(0)
    await expect(page.getByText('No API integrations yet')).toBeVisible()
    await expect(page.getByText('0 integration(s) · 0 active · 0 draft')).toBeVisible()
    expect(state.integrations).toHaveLength(0)
  })

  test('delete failure shows a permission error first in the dialog content', async ({ page }) => {
    const state = createApiIntegrationState()
    seedActiveIntegration(state)
    state.denyDelete = true
    await setup(page, state)

    await page.goto('/api-integrations')
    await rowFor(page, 'Zendesk Support')
      .getByRole('button', { name: 'Delete integration' })
      .click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: 'Delete integration' }).click()

    await expect(dialog.getByText('Permission Denied:')).toBeVisible()
    await expect(dialog.getByText(/integration::api_integration/)).toBeVisible()
    // Error is the first element of the dialog content.
    const firstChildText = await dialog
      .locator('.MuiDialogContent-root > *')
      .first()
      .textContent()
    expect(firstChildText ?? '').toContain('Permission Denied:')
    await expect(rowFor(page, 'Zendesk Support')).toBeVisible()

    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
  })
})
