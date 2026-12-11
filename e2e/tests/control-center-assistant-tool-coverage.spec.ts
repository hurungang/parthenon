import { expect, test } from '@playwright/test'
import { apiIsReachable, mockApiCatchAllProxyAware, standardSetup } from './_helpers'

/**
 * Task 6.5 — Control Center Assistant tool-coverage E2E.
 *
 * Two layers, deliberately separated:
 *
 * A. "Integrations coverage journey" — ⚠️ MOCKED TRANSPORT.
 *    The WebSocket + REST layers are mocked with `page.route()`; this spec
 *    asserts the UI JOURNEY SHAPE only (canonical preview → approval →
 *    created record visible in the destination screen). It is NOT evidence
 *    that the assistant can create a notification channel: that capability
 *    is proven by the backend integration tests
 *    (`backend/tests/integration/test_management_toolset_end_to_end.py`,
 *    `test_management_tool_full_field_parity.py`) and by the real-backend MCP
 *    suite in section B of this file.
 *
 * B. "Real Backend Integration" — no mocks.
 *    Drives the live Communication Hub MCP protocol server (`/mcp`, :8002)
 *    with a real privileged session (multi-tenancy `X-Tenant: root`), proving
 *    the wider tool inventory, the read-only observation families, the
 *    idempotent notification-channel write, the credential boundary on the
 *    API-key lifecycle, the never-delete refusals, and fail-closed behaviour
 *    for a role-less member.
 */

// ---------------------------------------------------------------------------
// A. Mocked transport — UI journey shape
// ---------------------------------------------------------------------------

const OPS_CHANNEL_PREVIEW = [
  '**Create Notification Channel: Ops Alerts**',
  '',
  '| Field | Value |',
  '| --- | --- |',
  '| name | Ops Alerts |',
  '| channel_type | SLACK_WEBHOOK |',
  '| description | Ops alerts for the on-call channel |',
].join('\n')

const OPS_CHANNEL = {
  id: 'chan-ops-alerts',
  name: 'Ops Alerts',
  channel_type: 'SLACK_WEBHOOK',
  description: 'Ops alerts for the on-call channel',
  is_active: true,
  properties: [],
  created_at: '2026-12-10T00:00:00Z',
  updated_at: '2026-12-10T00:00:00Z',
}

let approved = false

test.describe('Control Center Assistant — Integrations coverage journey (mocked WS/API)', () => {
  test.beforeEach(async ({ page }) => {
    // Lowest-priority hermetic catch-all FIRST: an unmocked API request that
    // reached the real backend would 401 and trip the axios interceptor.
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)
    approved = false

    // Transport is mocked: the real conversation loop is exercised by the
    // backend integration tests and by section B below.
    await page.route('**/ws/**', (route) => route.abort())

    // Agent-types filter on the history page.
    await page.route('**/api/v1/agents/types*', (route) =>
      route.fulfill({ status: 200, body: JSON.stringify([]) }),
    )

    // The created channel appears in the notifications screen only after the
    // write is approved (mirrors "a reported success is immediately visible").
    await page.route('**/api/v1/notifications/channels*', (route) =>
      route.fulfill({
        status: 200,
        body: JSON.stringify(approved ? [OPS_CHANNEL] : []),
      }),
    )
    await page.route('**/api/v1/notifications/recipient-groups*', (route) =>
      route.fulfill({ status: 200, body: JSON.stringify([]) }),
    )
    await page.route('**/api/v1/notifications/logs*', (route) =>
      route.fulfill({ status: 200, body: JSON.stringify([]) }),
    )

    const iso = new Date().toISOString()

    // Session list: the history page hides ACTIVE sessions, so list it closed.
    await page.route('**/api/v1/conversations*', (route) =>
      route.fulfill({
        status: 200,
        body: JSON.stringify([
          {
            id: 'sess-int-coverage',
            agent_type_id: 'at-assistant',
            title: 'Create Ops Alerts channel',
            channel: 'web',
            status: 'closed',
            turn_count: 3,
            created_at: iso,
            updated_at: iso,
          },
        ]),
      }),
    )

    // Session detail carries the canonical preview table turn.
    await page.route('**/api/v1/conversations/sess-int-coverage*', (route) =>
      route.fulfill({
        status: 200,
        body: JSON.stringify({
          id: 'sess-int-coverage',
          agent_type_id: 'at-assistant',
          title: 'Create Ops Alerts channel',
          channel: 'web',
          status: 'active',
          turn_count: 3,
          created_at: iso,
          updated_at: iso,
          turns: [
            {
              id: 't-1',
              session_id: 'sess-int-coverage',
              role: 'user',
              turn_type: 'message',
              content: 'Create a Slack notification channel called Ops Alerts.',
              intervene_request_id: null,
              token_count: null,
              created_at: iso,
              tool_calls: [],
            },
            {
              id: 't-2',
              session_id: 'sess-int-coverage',
              role: 'agent',
              turn_type: 'message',
              content: OPS_CHANNEL_PREVIEW,
              intervene_request_id: 'req-int-coverage',
              token_count: null,
              created_at: iso,
              tool_calls:
                approved
                  ? [
                      {
                        id: 'tc-1',
                        tool_name: 'cc____create_notification_channel',
                      },
                    ]
                  : [],
            },
          ],
        }),
      }),
    )

    await page.route(
      '**/api/v1/conversations/sess-int-coverage/interventions/pending*',
      (route) =>
        route.fulfill({
          status: 200,
          body: JSON.stringify(
            approved
              ? []
              : [
                  {
                    id: 'req-int-coverage',
                    request_id: 'req-int-coverage',
                    intervention_type: 'approval',
                    reason: OPS_CHANNEL_PREVIEW,
                    status: 'pending',
                    conversation_session_id: 'sess-int-coverage',
                    delegation_depth: 0,
                    created_at: iso,
                  },
                ],
          ),
        }),
    )

    await page.route(
      '**/api/v1/conversations/sess-int-coverage/interventions/*/respond*',
      async (route) => {
        approved = true
        const body = route.request().postDataJSON()
        expect(body.approval_value).toBe(true)
        return route.fulfill({
          status: 200,
          body: JSON.stringify({
            id: 'resp-int-coverage',
            request_id: 'req-int-coverage',
            operator_user_id: 'user-1',
            approval_value: true,
            responded_at: iso,
          }),
        })
      },
    )

    // Operator intervention inbox.
    await page.route('**/api/v1/intervene/requests*', (route) => {
      if (route.request().url().includes('/respond')) {
        return route.continue()
      }
      return route.fulfill({
        status: 200,
        body: JSON.stringify(
          approved
            ? []
            : [
                {
                  id: 'req-int-coverage',
                  agent_session_id: null,
                  agent_type_id: 'at-assistant',
                  conversation_session_id: 'sess-int-coverage',
                  intervention_type: 'approval',
                  reason: OPS_CHANNEL_PREVIEW,
                  status: 'pending',
                  delegation_depth: 0,
                  created_at: iso,
                },
              ],
        ),
      })
    })

    // Approving from the inbox must POST approval_value: true (asserted here)
    // and flips the mocked persisted state.
    await page.route('**/api/v1/intervene/requests/*/respond*', async (route) => {
      approved = true
      const body = route.request().postDataJSON()
      expect(body.approval_value).toBe(true)
      return route.fulfill({
        status: 200,
        body: JSON.stringify({
          id: 'resp-int-coverage',
          request_id: 'req-int-coverage',
          operator_user_id: 'user-1',
          approval_value: true,
          responded_at: iso,
        }),
      })
    })
    await page.route('**/api/v1/intervene/metrics*', (route) =>
      route.fulfill({
        status: 200,
        body: JSON.stringify({
          pending_count: 0,
          avg_response_time_seconds: 0,
          resolution_rate: 1,
        }),
      }),
    )
    await page.route('**/api/v1/health*', (route) =>
      route.fulfill({ status: 200, body: JSON.stringify({ status: 'ok' }) }),
    )
  })

  test('preview is presented, approval is sent, and the channel is visible afterwards', async ({
    page,
  }) => {
    // Step 1: the history list shows the session, and expanding it renders
    // the canonical preview table (name / channel_type / description).
    await page.goto('/conversations')
    await page.waitForLoadState('load')
    const firstRow = page.locator('table tbody tr').first()
    await expect(firstRow.getByText('sess-int…')).toBeVisible()
    await expect(firstRow.getByText('web')).toBeVisible()
    await firstRow.locator('button').first().click()
    await expect(page.getByText('**Create Notification Channel: Ops Alerts**')).toBeVisible()
    await expect(page.getByText('| Field | Value |')).toBeVisible()
    await expect(page.getByText('| name | Ops Alerts |')).toBeVisible()
    await expect(page.getByText('| channel_type | SLACK_WEBHOOK |')).toBeVisible()
    await expect(page.getByText('| description | Ops alerts for the on-call channel |')).toBeVisible()

    // Step 2: approving from the intervention inbox sends approval_value: true
    // (asserted inside the respond mocks) and resolves the request.
    await page.goto('/agents/intervene')
    await page.waitForLoadState('load')
    await page
      .getByRole('button', { name: /respond/i })
      .first()
      .click()
    await page
      .getByRole('button', { name: /approve|confirm|yes/i })
      .first()
      .click()

    // Step 3: the created channel is visible on the notifications screen
    // (channel list tab) WITHOUT a page-level reload of the app state.
    await page.goto('/notifications')
    await page.waitForLoadState('load')
    const table = page.locator('table').first()
    await expect(table.getByText('Ops Alerts')).toBeVisible()
    await expect(table.getByText('Slack', { exact: true })).toBeVisible()
  })
})

// ---------------------------------------------------------------------------
// B. Real backend — MCP protocol server on :8002, Control Center on :8000
// ---------------------------------------------------------------------------

const API = 'http://localhost:8000/api/v1'
const CH_MCP = 'http://localhost:8002/mcp'
const TENANT = 'root'
const ADMIN_EMAIL = 'admin@parthenon.local'
const ADMIN_PASSWORD = 'admin'
const MEMBER_EMAIL = 'e2e-ds-persistent@e2e.test'
const MEMBER_PASSWORD = 'E2ePassword1'

interface McpCall {
  status: number
  text: string
  payload: any
  rpcError: any
}

let cachedAdminToken: string | null = null
let rpcId = 1

async function login(email: string, password: string): Promise<string | null> {
  try {
    const res = await fetch(`${API}/auth/login-password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
    if (res.status !== 200) return null
    const body = (await res.json()) as { access_token?: string }
    return body.access_token ?? null
  } catch {
    return null
  }
}

async function adminToken(): Promise<string | null> {
  if (cachedAdminToken) return cachedAdminToken
  cachedAdminToken = await login(ADMIN_EMAIL, ADMIN_PASSWORD)
  return cachedAdminToken
}

/** POST a JSON-RPC envelope to the CH MCP server for a tenant-bound session. */
async function mcp(token: string, method: string, params?: unknown): Promise<Response> {
  return fetch(CH_MCP, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'X-Tenant': TENANT,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      jsonrpc: '2.0',
      id: rpcId++,
      method,
      ...(params === undefined ? {} : { params }),
    }),
  })
}

async function listTools(token: string): Promise<string[]> {
  const init = await mcp(token, 'initialize', {})
  expect(init.status).toBe(200)

  const res = await mcp(token, 'tools/list')
  expect(res.status).toBe(200)
  const body = (await res.json()) as { result?: { tools?: Array<{ name: string }> } }
  return (body.result?.tools ?? []).map((t) => t.name)
}

async function callTool(
  token: string,
  name: string,
  args: Record<string, unknown> = {},
): Promise<McpCall> {
  const res = await mcp(token, 'tools/call', { name, arguments: args })
  const body = (await res.json()) as {
    result?: { content?: Array<{ text?: string }> }
    error?: unknown
  }
  const text = body.result?.content?.[0]?.text ?? ''
  let payload: any = null
  try {
    payload = text ? JSON.parse(text) : null
  } catch {
    payload = null
  }
  return { status: res.status, text, payload, rpcError: body.error ?? null }
}

test.describe('Real Backend Integration - assistant tool coverage (MCP)', () => {
  test.describe.configure({ mode: 'serial' })

  test.beforeEach(async ({ request }) => {
    // `apiIsReachable` probes the unauthenticated /api/v1/health route. In this
    // multi-tenant deployment that route is auth-gated (403 "Tenant could not
    // be resolved" without credentials), so a successful privileged login is
    // the authoritative reachability signal; the probe stays as a fast path.
    const probed = await apiIsReachable(request)
    const token = await adminToken()
    const reachable = probed || token !== null

    test.skip(!reachable, 'Live backend not reachable on :8000')
    test.skip(!token, 'Privileged dev account login failed (admin@parthenon.local)')
  })

  test('tools/list exposes the new families and no delete/remove verb', async () => {
    test.setTimeout(120_000)
    const token = (await adminToken()) as string
    const names = await listTools(token)

    expect(names.length).toBeGreaterThan(0)
    // New-family tools (Integrations + read-only observation) are projected.
    expect(names).toContain('cc____create_notification_channel')
    expect(names).toContain('cc____list_notification_channels')
    expect(names).toContain('cc____list_execution_history')
    expect(names).toContain('cc____list_dashboard_metrics')

    // Destructive capability must not exist anywhere in the vocabulary.
    expect(names.filter((n) => /(^|____)(delete|remove)_/.test(n))).toEqual([])
  })

  test('list_execution_history answers from real history (read-only)', async () => {
    test.setTimeout(120_000)
    const token = (await adminToken()) as string
    const result = await callTool(token, 'cc____list_execution_history', {})

    expect(result.rpcError).toBeNull()
    expect(Array.isArray(result.payload?.records)).toBe(true)
    for (const record of (result.payload?.records ?? []).slice(0, 5)) {
      expect(typeof record.id).toBe('string')
      expect(typeof record.status).toBe('string')
      expect(record).toHaveProperty('agent_type_name')
    }
    // A read-only family never reports an applied write marker.
    expect(result.text).not.toContain('already_applied')
  })

  test('list_dashboard_metrics answers snapshot counts (read-only observability)', async () => {
    test.setTimeout(120_000)
    const token = (await adminToken()) as string
    const result = await callTool(token, 'cc____list_dashboard_metrics', {})

    expect(result.rpcError).toBeNull()
    expect(Array.isArray(result.payload?.records)).toBe(true)
    expect(result.payload.records.length).toBeGreaterThan(0)

    const snapshot = result.payload.records[0].snapshot_counts
    expect(snapshot).toBeTruthy()
    expect(typeof snapshot).toBe('object')
    // Counts are numeric facts, not a permission error payload.
    expect(Object.keys(snapshot).length).toBeGreaterThan(0)
    for (const value of Object.values(snapshot)) {
      expect(typeof value).toBe('number')
    }
  })

  test('notification channel create is idempotent and never leaks a secret value', async () => {
    test.setTimeout(120_000)
    const token = (await adminToken()) as string
    const channelName = 'e2e-cc-coverage-channel'

    const before = await callTool(token, 'cc____list_notification_channels', {})
    expect(before.rpcError).toBeNull()
    expect(Array.isArray(before.payload?.records)).toBe(true)

    const existing = (before.payload.records as Array<{ name: string }>).find(
      (r) => r.name === channelName,
    )
    if (!existing) {
      // Duplicate names are rejected, so only create when absent.
      const created = await callTool(token, 'cc____create_notification_channel', {
        name: channelName,
        data: {
          channel_type: 'SLACK_WEBHOOK',
          description: 'E2E coverage',
        },
      })
      expect(created.rpcError).toBeNull()
      expect(created.payload?.record?.name).toBe(channelName)
      expect(created.payload?.record?.channel_type).toBe('SLACK_WEBHOOK')
    }

    const after = await callTool(token, 'cc____list_notification_channels', {})
    const listed = (after.payload?.records as Array<any>).find((r) => r.name === channelName)
    expect(listed).toBeTruthy()
    expect(listed.channel_type).toBe('SLACK_WEBHOOK')
    expect(listed.is_active).toBe(true)

    // Credential boundary: the list exposes configuration indicators only,
    // never a property value.
    for (const field of ['password', 'secret', 'token', 'api_key']) {
      expect(after.text).not.toMatch(new RegExp(`"${field}"\\s*:\\s*"[^"]+"`))
    }
    for (const indicator of (listed.property_indicators ?? []) as Array<Record<string, unknown>>) {
      expect(Object.keys(indicator)).toContain('key')
      expect(Object.keys(indicator)).toContain('configured')
      expect(Object.keys(indicator)).not.toContain('value')
      expect(Object.keys(indicator)).not.toContain('secret')
    }
  })

  test('API-key lifecycle: create mints no plaintext and revoke is idempotent', async () => {
    test.setTimeout(120_000)
    const token = (await adminToken()) as string
    const baseName = 'e2e-cc-coverage-api-key'

    // The role must already be assigned to the identity.
    const identities = await callTool(token, 'cc____list_agent_identities', {})
    const identity = ((identities.payload?.records ?? []) as Array<any>).find(
      (r) => Array.isArray(r.role_ids) && r.role_ids.length > 0,
    )
    test.skip(!identity, 'No agent identity with an assigned role exists on this account')

    // Re-running must not fail on the duplicate-name guard, but the create
    // result (and therefore the credential boundary) must still be exercised.
    const listed = await callTool(token, 'cc____list_agent_api_keys', {})
    const nameTaken = ((listed.payload?.records ?? []) as Array<{ name: string }>).some(
      (r) => r.name === baseName,
    )
    const keyName = nameTaken ? `${baseName}-${Date.now()}` : baseName

    const created = await callTool(token, 'cc____create_agent_api_key', {
      name: keyName,
      data: {
        agent_identity_id: identity.id,
        agent_role_id: identity.role_ids[0],
      },
    })
    expect(created.rpcError).toBeNull()
    expect(created.payload?.record?.name, `raw create result: ${created.text}`).toBe(keyName)
    expect(created.payload?.record?.status).toBe('active')

    // One-time secret is delivered via the UI, never through the assistant.
    expect(typeof created.payload?.credential_delivery).toBe('string')
    expect((created.payload?.credential_delivery as string).length).toBeGreaterThan(0)
    expect(created.payload?.key_prefix).toBe('phn_sk_')
    const createdText = JSON.stringify(created.payload)
    expect(createdText).not.toMatch(/phn_sk_[A-Za-z0-9]/)

    // Revoke is never a delete and is exactly-once.
    const first = await callTool(token, 'cc____revoke_agent_api_key', { name: keyName })
    expect(first.rpcError).toBeNull()
    expect(first.payload?.status).toBe('revoked')
    expect([true, false]).toContain(first.payload?.already_applied)

    const second = await callTool(token, 'cc____revoke_agent_api_key', { name: keyName })
    expect(second.rpcError).toBeNull()
    expect(second.payload?.status).toBe('revoked')
    expect(second.payload?.already_applied).toBe(true)

    const keys = await callTool(token, 'cc____list_agent_api_keys', {})
    const record = ((keys.payload?.records ?? []) as Array<any>).find((r) => r.name === keyName)
    expect(record?.status).toBe('revoked')
    expect(JSON.stringify(keys.payload)).not.toMatch(/phn_sk_[A-Za-z0-9]/)
  })

  test('destructive and platform-console requests are refused in-band', async () => {
    test.setTimeout(120_000)
    const token = (await adminToken()) as string

    const deletion = await callTool(token, 'cc____delete_skill', {})
    expect(deletion.rpcError).toBeNull()
    expect(deletion.text).toContain('deletion_not_supported')

    const platform = await callTool(token, 'cc____create_platform_tenant', {
      name: 'e2e-out-of-scope-tenant',
    })
    expect(platform.rpcError).toBeNull()
    expect(platform.text).toContain('out_of_scope')
  })

  test('a role-less root member sees zero management tools (fail-closed)', async () => {
    test.setTimeout(120_000)
    const memberToken = await login(MEMBER_EMAIL, MEMBER_PASSWORD)
    test.skip(!memberToken, 'Role-less member account login unavailable')

    const names = await listTools(memberToken as string)
    expect(names).toEqual([])
  })
})
