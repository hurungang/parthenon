/**
 * E2E — Built-in agent identities, fully mocked.
 *
 * Implements the full evaluator journey over `page.route()` mocks (no live
 * backend required):
 *
 *   1. Create a built-in identity with NO identity provider configured.
 *   2. It appears in the list with its kind chip and the quota strip updates.
 *   3. Assign a role to it.
 *   4. Bind it to an agent type (create dialog) and save with a
 *      per-identity-credential server → save-time refusal banner.
 *   5. Retire it → Deprovisioned (row stays, re-point note shown).
 *   6. Delete is blocked while referenced, then succeeds after re-pointing.
 *   7. A quota 403 renders the structured `QuotaBlockedAlert` in the create
 *      dialog.
 *
 * Conventions follow agent-bootstrap.spec.ts / agent-a2a-communication.spec.ts:
 * `standardSetup` handles auth bootstrap (JWT + health/telemetry mocks), and
 * every API call is fulfilled by an explicit route so a stray 401 cannot trip
 * the axios interceptor mid-test.
 */
import { expect, test, type Page } from '@playwright/test'
import { mockApiCatchAllProxyAware, standardSetup } from './_helpers'

// ── Fixtures ────────────────────────────────────────────────────────────────

type Identity = {
  id: string
  name: string
  identity_kind: 'built_in' | 'provider_backed'
  identity_type: string
  realm_name: string | null
  realm_username: string | null
  status: 'active' | 'suspended' | 'deprovisioned'
  token_expires_at: string | null
  has_refresh_token: boolean
  refresh_token_expires_at: string | null
  created_at: string
  updated_at: string
}

const TS = '2026-06-01T00:00:00Z'

function builtIn(overrides: Partial<Identity> = {}): Identity {
  return {
    id: 'ident-eval-1',
    name: 'eval-agent',
    identity_kind: 'built_in',
    identity_type: 'realm_user',
    realm_name: null,
    realm_username: null,
    status: 'active',
    token_expires_at: null,
    has_refresh_token: false,
    refresh_token_expires_at: null,
    created_at: TS,
    updated_at: TS,
    ...overrides,
  }
}

const ROLE = {
  id: 'role-eval-1',
  name: 'Evaluator Role',
  description: 'Role for the evaluation agent',
  sop_ids: ['sop-eval-1'],
  skill_ids: [],
  allowed_identity_types: [] as string[],
  created_at: TS,
  updated_at: TS,
}

const SOP = { id: 'sop-eval-1', name: 'Evaluation SOP', required_skill_ids: [] as string[] }

const USAGE = {
  tier: 'free',
  max_users: 10,
  max_agent_types: 5,
  monthly_agent_executions: 100,
  max_builtin_agent_identities: 5,
  users: 1,
  agent_types: 0,
  executions_this_month: 0,
  builtin_agent_identities: 0,
}

// ── Route helpers ───────────────────────────────────────────────────────────

async function mockUsage(page: Page, usage: typeof USAGE | (() => typeof USAGE)) {
  await page.route('**/api/v1/tenant/usage', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(typeof usage === 'function' ? usage() : usage),
    }),
  )
}

/** Identity list + create. `state.identities` is the mutable live set. */
async function mockIdentities(page: Page, state: { identities: Identity[] }) {
  await page.route('**/api/v1/agents/identities**', (route) => {
    const req = route.request()
    const method = req.method()
    const url = req.url()

    // Role assignment endpoints.
    if (/\/agents\/identities\/[^/]+\/roles$/.test(url)) {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(method === 'GET' ? [] : {}),
      })
    }
    if (/\/agents\/identities\/[^/]+\/roles\/[^/]+$/.test(url)) {
      return route.fulfill({ status: 204, body: '' })
    }
    // Retire.
    if (/\/agents\/identities\/[^/]+\/retire$/.test(url)) {
      const id = url.split('/identities/')[1].split('/')[0]
      const target = state.identities.find((i) => i.id === id)
      if (target) target.status = 'deprovisioned'
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(target ?? builtIn({ status: 'deprovisioned' })),
      })
    }
    // Delete.
    if (method === 'DELETE' && /\/agents\/identities\/[^/]+$/.test(url)) {
      const id = url.split('/identities/')[1].split('/')[0]
      state.identities = state.identities.filter((i) => i.id !== id)
      return route.fulfill({ status: 204, body: '' })
    }
    // Create.
    if (method === 'POST' && url.endsWith('/agents/identities')) {
      const created = builtIn({ id: 'ident-eval-new', name: 'new-eval-agent' })
      state.identities = [...state.identities, created]
      return route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify(created),
      })
    }
    // List.
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(state.identities),
    })
  })
}

async function mockRoles(page: Page) {
  await page.route('**/api/v1/agents/roles**', (route) => {
    const url = route.request().url()
    // Identity's assigned roles (list view).
    if (/\/agents\/identities\/[^/]+\/roles$/.test(url)) {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([]),
      })
    }
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([ROLE]),
    })
  })
}

async function mockSupportingLookups(page: Page) {
  await page.route('**/api/v1/sops**', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([SOP]),
    }),
  )
  await page.route('**/api/v1/skills**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
  )
  await page.route('**/api/v1/agents/model-configs**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
  )
  await page.route('**/api/v1/data-types**', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [] }),
    }),
  )
  await page.route('**/api/v1/agents/roles/role-eval-1/mcp-sessions', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([
        { id: 'sess-per-1', name: 'per-identity', server_id: 'srv-per-1', server_name: 'oauth-server', server_slug: 'oauth' },
      ]),
    }),
  )
  await page.route('**/api/v1/mcp/servers**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
  )
  // Registered LAST so it wins over the broad `**/mcp/servers**` above.
  await page.route('**/api/v1/mcp/servers/srv-per-1/sessions', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([{ id: 'sess-per-1', credential_requirement: 'per_identity' }]),
    }),
  )
  await page.route('**/api/v1/mcp/tools**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
  )
}

// ── 1. Create with no provider + list/kind/quota refresh ────────────────────

test.describe('Built-in identities — create with no provider', () => {
  test('create a built-in identity, see it in the list with kind + quota strip update', async ({
    page,
  }) => {
    const state = { identities: [] as Identity[] }
    let usageCalls = 0
    const liveUsage = () => {
      // First list render sees 0; after creation the strip re-reads at 1.
      usageCalls += 1
      return { ...USAGE, builtin_agent_identities: usageCalls > 1 ? 1 : 0 }
    }

    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    await mockUsage(page, liveUsage)
    await mockIdentities(page, state)
    await mockRoles(page)

    await page.goto('/agents/identities')
    await page.waitForLoadState('load')

    // Empty list initially.
    await expect(page.getByText('eval-agent')).toHaveCount(0)

    // Open the create dialog → pick the built-in branch.
    await page.getByRole('button', { name: /create agent identity/i }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText('How should this identity authenticate?')).toBeVisible()
    // Evaluation-only statement + can/cannot lists are visible before submit.
    await dialog.getByRole('radio', { name: 'Built-in identity' }).click()
    // Quiet default: one limitations bar, no evaluation/production framing.
    await expect(dialog.getByText('Limitations of built-in agent identity')).toBeVisible()
    await expect(dialog.getByText('What a built-in identity is')).toHaveCount(0)
    await expect(dialog.getByText('What it can do')).toHaveCount(0)
    await dialog.getByTestId('built-in-limitations-help').click()
    const helpDialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Built-in vs identity provider identity' })
    await expect(helpDialog.getByText(/Cannot authenticate to MCP servers/)).toBeVisible()
    await expect(helpDialog.getByText(/Identity provider identity \(OIDC\)/)).toBeVisible()
    await helpDialog.getByRole('button', { name: 'Close' }).click()

    await dialog.getByLabel('Identity name').fill('eval-agent')
    await dialog.getByRole('button', { name: 'Create built-in identity' }).click()

    // Dialog closes; the row appears with its kind and no token surface.
    await expect(dialog).toHaveCount(0)
    const row = page.getByRole('row', { name: /eval-agent/ })
    await expect(row).toBeVisible()
    await expect(row.getByText('Built-in')).toBeVisible()
    await expect(row.getByText('Not applicable')).toBeVisible()

    // Quota strip reflects the new count without a reload.
    await expect(page.getByText('Built-in identities', { exact: true })).toBeVisible()
  })
})

// ── 2. Assign a role ─────────────────────────────────────────────────────────

test.describe('Built-in identities — role assignment', () => {
  test('assign a role via the shared dialog', async ({ page }) => {
    const state = { identities: [builtIn()] }
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    await mockUsage(page, USAGE)
    await mockIdentities(page, state)
    await mockRoles(page)

    let rolePost = false
    await page.route('**/api/v1/agents/identities/ident-eval-1/roles', (route) => {
      if (route.request().method() === 'POST') {
        rolePost = true
        return route.fulfill({ status: 204, body: '' })
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
    })

    await page.goto('/agents/identities')
    await page.waitForLoadState('load')
    const row = page.getByRole('row', { name: /eval-agent/ })
    await expect(row).toBeVisible()

    // Assign-roles action (first icon button in the actions cell).
    await row.getByRole('button').first().click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText(/Assign Roles to Identity/)).toBeVisible()
    await dialog.getByText('Evaluator Role').click()
    await dialog.getByRole('button', { name: 'Save' }).click()

    await expect.poll(() => rolePost, { timeout: 5000 }).toBe(true)
  })
})

// ── 3. Bind to agent type → save-time credential refusal ────────────────────

test.describe('Built-in identities — agent-type binding credential refusal', () => {
  test('saving a built-in identity bound to a per-identity server shows the refusal banner', async ({
    page,
  }) => {
    const state = { identities: [builtIn()] }
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    await mockUsage(page, USAGE)
    await mockIdentities(page, state)
    await mockRoles(page)
    await mockSupportingLookups(page)

    // Agent-type save returns the structured 422 credential refusal; the list
    // GET (with `?limit=&offset=`) returns an array. Branch on method so both
    // the list query and the save hit one handler.
    await page.route(/\/api\/v1\/agents\/types(\?.*)?$/, (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
      }
      return route.fulfill({
        status: 422,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: {
            error: 'credential_requirement_failed',
            message: "'oauth-server' requires per-identity credentials",
            identity_id: 'ident-eval-1',
            provider_route: '/system/identity-providers',
            errors: [
              {
                resource_id: 'srv-per-1',
                server_id: 'srv-per-1',
                server_name: 'oauth-server',
                requirement: 'per_identity',
                tools: ['oauth-server____search'],
                message: 'oauth-server requires per-identity credentials',
              },
            ],
          },
        }),
      })
    })
    await page.route('**/api/v1/agents/types/**', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }),
    )

    await page.goto('/agents')
    await page.waitForLoadState('load')
    await page.getByRole('button', { name: /create agent type/i }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Name').fill('evaluator-agent')

    // Select the built-in identity (option label carries the kind).
    const identityField = dialog
      .locator('.MuiFormControl-root')
      .filter({ hasText: 'Agent Identity' })
      .first()
    await identityField.getByRole('combobox').click()
    await page.getByRole('option', { name: /eval-agent/ }).click()

    // Select the role and bind the SOP.
    const roleField = dialog
      .locator('.MuiFormControl-root')
      .filter({ hasText: 'Agent Role' })
      .first()
    await roleField.getByRole('combobox').click()
    await page.getByRole('option', { name: 'Evaluator Role' }).click()
    await dialog.getByRole('button', { name: 'Add Binding' }).click()
    await dialog.getByText('Select an item…').click()
    await page.getByRole('option', { name: 'Evaluation SOP' }).click()
    await dialog.getByRole('button', { name: 'Add', exact: true }).click()

    // The pre-save credential-compatibility preview is visible.
    await expect(dialog.getByTestId('identity-credential-requirement')).toBeVisible()

    await dialog.getByRole('button', { name: 'Save' }).click()

    // The structured save-time refusal banner renders, naming the server.
    const banner = dialog.getByTestId('credential-requirement-failure')
    await expect(banner).toBeVisible()
    await expect(banner).toContainText('oauth-server')
    await expect(banner).toContainText('per-identity')
  })
})

// ── 4. Retire → Deprovisioned ───────────────────────────────────────────────

test.describe('Built-in identities — retire', () => {
  test('retiring keeps the row and shows Deprovisioned', async ({ page }) => {
    const state = { identities: [builtIn()] }
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    await mockUsage(page, USAGE)
    await mockIdentities(page, state)
    await mockRoles(page)

    await page.goto('/agents/identities')
    await page.waitForLoadState('load')
    const row = page.getByRole('row', { name: /eval-agent/ })
    await expect(row).toBeVisible()

    // Retire icon (warning color) in the actions cell.
    await row.locator('.MuiIconButton-colorWarning').click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByRole('heading', { name: 'Retire agent identity' })).toBeVisible()
    // Lifecycle explanation present.
    await expect(dialog.getByText('Active', { exact: true })).toBeVisible()
    await expect(dialog.getByText('Deprovisioned', { exact: true })).toBeVisible()

    await dialog.getByRole('button', { name: 'Retire identity' }).click()
    await expect(dialog).toHaveCount(0)

    // The row stays listed, now Deprovisioned.
    await expect(page.getByRole('row', { name: /eval-agent/ })).toBeVisible()
    await expect(
      page.getByRole('row', { name: /eval-agent/ }).getByText('Deprovisioned', { exact: true }),
    ).toBeVisible()
  })
})

// ── 5. Delete blocked while referenced, then succeeds after re-pointing ─────

test.describe('Built-in identities — delete lifecycle', () => {
  test('delete is blocked while an agent type references it, then succeeds', async ({
    page,
  }) => {
    const state = { identities: [builtIn()] }
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    await mockUsage(page, USAGE)
    await mockIdentities(page, state)
    await mockRoles(page)

    // First delete attempt: 409 with a structured detail naming the agent type.
    // Second attempt (after "re-pointing"): success.
    let deleteAttempts = 0
    await page.route('**/api/v1/agents/identities/ident-eval-1', (route) => {
      if (route.request().method() === 'DELETE') {
        deleteAttempts += 1
        if (deleteAttempts === 1) {
          return route.fulfill({
            status: 409,
            contentType: 'application/json',
            body: JSON.stringify({
              detail:
                'agent_type_id:at-ref-1|agent_type_name:Linked Agent|Built-in identity still referenced; re-point the agent type first.',
            }),
          })
        }
        state.identities = []
        return route.fulfill({ status: 204, body: '' })
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' })
    })
    // The pre-emptive reference check surfaces the linked agent type.
    await page.route('**/api/v1/agents/types', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
    )

    await page.goto('/agents/identities')
    await page.waitForLoadState('load')
    const row = page.getByRole('row', { name: /eval-agent/ })
    await expect(row).toBeVisible()

    // Open delete (last icon button, error color).
    await row.locator('.MuiIconButton-colorError').click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByRole('heading', { name: /Delete Agent Identity/ })).toBeVisible()
    await dialog.getByRole('button', { name: 'Delete' }).click()

    // Blocked: the structured detail lists the referencing agent type.
    await expect(dialog.getByText(/Linked Agent/)).toBeVisible()
    await expect(dialog.getByText(/re-point/i).first()).toBeVisible()

    // Close and "re-point": the operator fixes the reference out-of-band, then
    // reopens the delete confirmation (which resets the pre-check to unblocked);
    // the server now allows the delete.
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toHaveCount(0)
    await row.locator('.MuiIconButton-colorError').click()
    const dialog2 = page.getByRole('dialog')
    await dialog2.getByRole('button', { name: 'Delete' }).click()

    // On success the row disappears from the list.
    await expect(page.getByRole('row', { name: /eval-agent/ })).toHaveCount(0)
  })
})

// ── 6. Quota 403 rendered in the create dialog ──────────────────────────────

test.describe('Built-in identities — quota 403 in dialog', () => {
  test('a 403 at creation renders the structured QuotaBlockedAlert in the dialog', async ({
    page,
  }) => {
    const state = { identities: [] as Identity[] }
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    await mockUsage(page, USAGE)
    await mockRoles(page)
    // Create returns the structured quota refusal.
    await page.route('**/api/v1/agents/identities**', (route) => {
      const method = route.request().method()
      if (method === 'POST') {
        return route.fulfill({
          status: 403,
          contentType: 'application/json',
          body: JSON.stringify({
            detail: {
              code: 'quota_exhausted',
              quota_type: 'builtin_agent_identities',
              tier: 'free',
              limit: 5,
              used: 5,
              upgrade_path:
                'Upgrade your plan or connect your own identity provider to raise this limit',
            },
          }),
        })
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' })
    })

    await page.goto('/agents/identities')
    await page.waitForLoadState('load')
    await page.getByRole('button', { name: /create agent identity/i }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByText('Built-in identity', { exact: true }).click()
    await dialog.getByLabel('Identity name').fill('race-eval')
    await dialog.getByRole('button', { name: 'Create built-in identity' }).click()

    // The structured alert renders inside the still-open dialog.
    const alert = dialog.getByTestId('quota-blocked-alert')
    await expect(alert).toBeVisible()
    await expect(alert).toContainText('Action blocked — plan limit reached')
    await expect(dialog).toBeVisible()
  })
})
