import { expect, test, type APIRequestContext } from '@playwright/test'

/**
 * Real Backend Integration - api integrations (S121).
 *
 * No route mocks: exercises the REAL Control Center API + migrated PostgreSQL
 * (migration `940e4aceb1c2` applied — run `alembic upgrade head` beforehand).
 * Covers the full version lifecycle at the API level:
 *
 * create integration → initial import (version 1 draft) → in-place exposure
 * toggle (no new version) → session (secret never echoed) → activate v1 →
 * upload newer spec → compare (changed-only) → save v2 (active unchanged,
 * decline activation) → verify availability → activate v2 →
 * verify availability/base_url mirror → rollback to v1 → verify restoration
 * and stable tool identity → cleanup (delete + slug reuse).
 *
 * Skips cleanly when the backend is unreachable. Provide REAL_API_TOKEN
 * (+ optional REAL_TENANT_SLUG) to reuse an existing tenant; otherwise a
 * fresh tenant is registered via the public database-backed endpoint.
 */

const API = process.env.REAL_API_BASE_URL || 'http://localhost:8000/api/v1'

interface RealAuth {
  token: string
  slug: string
}

async function login(email: string): Promise<string | null> {
  const resp = await fetch(`${API}/auth/login-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password: 'E2ePassword1' }),
  })
  if (resp.status !== 200) return null
  const body = (await resp.json()) as { access_token: string }
  return body.access_token
}

async function resolveAuth(): Promise<RealAuth> {
  if (process.env.REAL_API_TOKEN) {
    return {
      token: process.env.REAL_API_TOKEN,
      slug: process.env.REAL_TENANT_SLUG || '',
    }
  }
  const unique = `e2e-apiint-${Date.now()}-${Math.floor(Math.random() * 1e6)}`
  const email = `${unique}@e2e.test`
  const existing = await login(email)
  if (existing) return { token: existing, slug: unique }
  const resp = await fetch(`${API}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      email,
      password: 'E2ePassword1',
      organization_name: `E2E API Integration Org ${unique}`,
      slug: unique,
    }),
  })
  if (resp.status !== 200 && resp.status !== 201) {
    const text = await resp.text()
    throw new Error(`registration failed: ${resp.status} ${text}`)
  }
  const body = (await resp.json()) as {
    access_token?: string
    slug?: string
    tenant_slug?: string
  }
  if (body.access_token) {
    return {
      token: body.access_token,
      slug: body.slug ?? body.tenant_slug ?? unique,
    }
  }
  // Self-service registration requires email verification and returns no token
  // on a fresh database; fall back to the seeded dev account (same convention
  // as control-center-chatbot.real-backend.spec.ts).
  const devLogin = await fetch(`${API}/auth/login-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'admin@parthenon.local', password: 'admin' }),
  })
  if (devLogin.status === 200) {
    const devBody = (await devLogin.json()) as { access_token: string }
    return { token: devBody.access_token, slug: 'root' }
  }
  throw new Error(`registration returned no token and dev account login failed`)
}

function authHeaders(auth: RealAuth): Record<string, string> {
  return {
    Authorization: `Bearer ${auth.token}`,
    'Content-Type': 'application/json',
    ...(auth.slug ? { 'X-Tenant': auth.slug } : {}),
  }
}

const SPEC_V1 = JSON.stringify({
  openapi: '3.0.0',
  info: { title: 'E2E Items API', version: '1.0.0' },
  servers: [{ url: 'https://api.e2e.example/v1' }],
  paths: {
    '/items': {
      get: {
        operationId: 'listItems',
        summary: 'List items',
        description: 'Lists items from the E2E API',
      },
      post: {
        operationId: 'createItem',
        summary: 'Create item',
        description: 'Creates an item in the E2E API',
      },
    },
    '/items/{id}': {
      get: {
        operationId: 'getItem',
        summary: 'Get item',
        description: 'Gets one item from the E2E API',
      },
    },
  },
})

const SPEC_V2 = JSON.stringify({
  openapi: '3.0.0',
  info: { title: 'E2E Items API', version: '2.0.0' },
  servers: [{ url: 'https://api.e2e.example/v2' }],
  paths: {
    '/items': {
      get: {
        operationId: 'listItems',
        summary: 'List items',
        description: 'Lists items from the E2E API',
      },
      post: {
        operationId: 'createItem',
        summary: 'Create item',
        description: 'Creates an item in the E2E API',
      },
    },
    '/items/{id}': {
      get: {
        operationId: 'getItem',
        summary: 'Get item',
        description: 'Gets one item from the E2E API',
      },
    },
    '/things': {
      post: {
        operationId: 'createThing',
        summary: 'Create thing',
        description: 'Creates a thing in the E2E API',
      },
    },
  },
})

async function listTools(
  request: APIRequestContext,
  auth: RealAuth,
): Promise<Array<Record<string, unknown>>> {
  const resp = await request.get(`${API}/mcp/tools?limit=200&offset=0`, {
    headers: authHeaders(auth),
  })
  expect(resp.status()).toBe(200)
  const json = await resp.json()
  return Array.isArray(json) ? (json as Array<Record<string, unknown>>) : []
}

function findTool(
  tools: Array<Record<string, unknown>>,
  name: string,
): Record<string, unknown> | undefined {
  return tools.find((tool) => tool.name === name)
}

test.describe('Real Backend Integration - api integrations', () => {
  test('create → import v1 → toggle → session → activate → upgrade save v2 → activate → rollback', async ({
    request,
  }) => {
    test.setTimeout(180_000)

    // ── 0. Liveness — skip cleanly when no backend is running. ───────────
    let health = 0
    try {
      health = (await request.get(`${API}/health`)).status()
    } catch {
      health = 0
    }
    test.skip(health === 0, 'Live backend not reachable on :8000')

    const auth = await resolveAuth()
    const headers = authHeaders(auth)
    const slug = `e2e-apislug-${Date.now()}`
    const name = `e2e-apiint-${Date.now()}`
    const listToolName = `${slug}____listItems`
    const createToolName = `${slug}____createItem`
    const thingToolName = `${slug}____createThing`

    let integrationId: string | null = null
    try {
      // ── 1. Create draft integration ────────────────────────────────────
      const createResp = await request.post(`${API}/api-integrations`, {
        headers,
        data: { name, slug, description: 'E2E real-backend integration' },
      })
      expect(
        createResp.status(),
        `create failed: ${createResp.status()} ${await createResp.text()}`,
      ).toBe(201)
      const created = await createResp.json()
      integrationId = created.id as string
      expect(integrationId).toBeTruthy()
      expect(created.slug).toBe(slug)
      expect(created.status).toBe('draft')
      expect(created.active_version_id).toBeNull()

      // ── 2. Initial import creates draft version 1 (full catalogue, unexposed) ─
      const importResp = await request.post(`${API}/api-integrations/${integrationId}/spec-imports`, {
        headers,
        data: { content: SPEC_V1, source_format: 'json' },
      })
      expect(
        importResp.status(),
        `import failed: ${importResp.status()} ${await importResp.text()}`,
      ).toBe(201)
      const imported = await importResp.json()
      const v1Id = imported.version?.id ?? imported.created_version?.id
      expect(v1Id).toBeTruthy()
      expect(imported.version.version_number).toBe(1)
      expect(imported.version.status).toBe('draft')
      expect(imported.version.base_url).toBe('https://api.e2e.example/v1')
      expect(imported.version.created_by_id).toBeTruthy()
      expect(imported.version.created_at).toBeTruthy()
      expect(imported.catalogue_count).toBe(3)
      expect(imported.exposed_count).toBe(0)
      const importedOps = (imported.catalogue ?? imported.operations ?? []) as Array<
        Record<string, unknown>
      >
      expect(importedOps.map((op) => op.operation_key).sort()).toEqual([
        'createItem',
        'getItem',
        'listItems',
      ])
      expect(importedOps.every((op) => op.is_selected === false)).toBe(true)
      expect(importedOps.find((op) => op.operation_key === 'listItems')?.tool_name).toBe(
        listToolName,
      )

      // Draft exposes no tools.
      let tools = await listTools(request, auth)
      expect(findTool(tools, listToolName)).toBeUndefined()

      // ── 3. In-place exposure toggle (no new version) ───────────────────
      const toggleResp = await request.put(
        `${API}/api-integrations/${integrationId}/versions/${v1Id}/operations`,
        {
          headers,
          data: {
            operations: [
              {
                operation_key: 'listItems',
                is_selected: true,
                curated_description: 'Curated: List items from the E2E API',
              },
            ],
          },
        },
      )
      expect(
        toggleResp.status(),
        `toggle failed: ${toggleResp.status()} ${await toggleResp.text()}`,
      ).toBe(200)
      const toggled = await toggleResp.json()
      expect(toggled.exposed_count).toBe(1)
      expect(toggled.version_number).toBe(1)
      expect(toggled.version_status).toBe('draft')
      const versionsAfterToggle = await (
        await request.get(`${API}/api-integrations/${integrationId}/versions`, { headers })
      ).json()
      expect(versionsAfterToggle).toHaveLength(1)

      // ── 4. Session (API auth subset; secret never echoed) ──────────────
      const sessionSecret = `e2e-secret-${Date.now()}`
      const sessionResp = await request.post(`${API}/api-integrations/${integrationId}/sessions`, {
        headers,
        data: {
          name: 'E2E Production',
          description: 'Real backend session',
          auth_type: 'api_key',
          credential_config: { in: 'header', name: 'X-API-Key' },
          credentials: { api_key: sessionSecret },
          is_default: true,
          is_active: true,
        },
      })
      expect(
        sessionResp.status(),
        `session create failed: ${sessionResp.status()} ${await sessionResp.text()}`,
      ).toBe(201)
      const session = await sessionResp.json()
      const sessionId = session.id as string
      expect(session.credentials_configured).toBe(true)
      expect(session.is_default).toBe(true)
      expect(JSON.stringify(session)).not.toContain(sessionSecret)
      const sessionsAfter = await (
        await request.get(`${API}/api-integrations/${integrationId}/sessions`, { headers })
      ).json()
      expect(sessionsAfter).toHaveLength(1)
      expect(JSON.stringify(sessionsAfter)).not.toContain(sessionSecret)

      // ── 5. Activate version 1 explicitly ───────────────────────────────
      const activateV1 = await request.post(
        `${API}/api-integrations/${integrationId}/versions/${v1Id}/activate`,
        { headers },
      )
      expect(
        activateV1.status(),
        `activate v1 failed: ${activateV1.status()} ${await activateV1.text()}`,
      ).toBe(200)
      const activatedV1 = await activateV1.json()
      expect(activatedV1.active_version_id).toBe(v1Id)
      expect(activatedV1.activated_version.version_number).toBe(1)
      expect(activatedV1.activated_version.status).toBe('active')
      expect(activatedV1.integration_status).toBe('active')
      expect(activatedV1.exposed_count).toBe(1)

      const detailAfterV1 = await (
        await request.get(`${API}/api-integrations/${integrationId}`, { headers })
      ).json()
      expect(detailAfterV1.status).toBe('active')
      expect(detailAfterV1.active_version_number).toBe(1)
      // base_url mirror updated to version 1 snapshot
      expect(detailAfterV1.base_url).toBe('https://api.e2e.example/v1')
      expect(detailAfterV1.active_version?.base_url).toBe('https://api.e2e.example/v1')

      tools = await listTools(request, auth)
      const v1ListTool = findTool(tools, listToolName)
      expect(v1ListTool, 'listItems tool should be visible after activation').toBeTruthy()
      expect(v1ListTool?.server_kind).toBe('api')
      expect(v1ListTool?.server_status).toBe('active')
      expect(v1ListTool?.is_active).toBe(true)
      expect(v1ListTool?.availability).toBe('available')
      expect(v1ListTool?.description).toBe('Curated: List items from the E2E API')
      expect(findTool(tools, createToolName)).toBeUndefined()
      const v1ToolId = v1ListTool?.id as string

      // ── 6. Upload newer spec → compare (changed-only) → save v2 draft ──
      const compareResp = await request.post(
        `${API}/api-integrations/${integrationId}/versions/compare`,
        { headers, data: { content: SPEC_V2, source_format: 'json' } },
      )
      expect(
        compareResp.status(),
        `compare failed: ${compareResp.status()} ${await compareResp.text()}`,
      ).toBe(200)
      const comparison = await compareResp.json()
      const changed = (comparison.changed_operations ?? []) as Array<Record<string, unknown>>
      expect(changed).toHaveLength(1)
      expect(changed[0].operation_key).toBe('createThing')
      expect(changed[0].change_type).toBe('added')
      expect(comparison.counts?.added).toBe(1)
      expect(comparison.counts?.removed).toBe(0)
      expect(comparison.counts?.modified).toBe(0)
      expect(comparison.counts?.unchanged).toBe(3)
      // Compare creates nothing.
      const versionsAfterCompare = await (
        await request.get(`${API}/api-integrations/${integrationId}/versions`, { headers })
      ).json()
      expect(versionsAfterCompare).toHaveLength(1)

      const saveResp = await request.post(`${API}/api-integrations/${integrationId}/versions`, {
        headers,
        data: {
          content: SPEC_V2,
          source_format: 'json',
          operations: [
            { operation_key: 'listItems', is_selected: true },
            {
              operation_key: 'createThing',
              is_selected: true,
              curated_description: 'Curated: Creates a thing',
            },
          ],
        },
      })
      expect(
        saveResp.status(),
        `save v2 failed: ${saveResp.status()} ${await saveResp.text()}`,
      ).toBe(200)
      const saved = await saveResp.json()
      expect(saved.changed).toBe(true)
      const v2Id = saved.version?.id as string
      expect(v2Id).toBeTruthy()
      expect(saved.version.version_number).toBe(2)
      expect(saved.version.status).toBe('draft')
      expect(saved.version.base_version_id).toBe(v1Id)
      expect(saved.version.spec_version).toBe('2.0.0')
      expect(saved.version.base_url).toBe('https://api.e2e.example/v2')

      // Declining activation: active version, mirror, tools and sessions unchanged.
      const detailAfterSave = await (
        await request.get(`${API}/api-integrations/${integrationId}`, { headers })
      ).json()
      expect(detailAfterSave.active_version_number).toBe(1)
      expect(detailAfterSave.active_version_id).toBe(v1Id)
      expect(detailAfterSave.base_url).toBe('https://api.e2e.example/v1')
      tools = await listTools(request, auth)
      expect(findTool(tools, createToolName)).toBeUndefined()
      expect(findTool(tools, thingToolName)).toBeUndefined()
      expect(findTool(tools, listToolName)?.id).toBe(v1ToolId)

      const versions = (await (
        await request.get(`${API}/api-integrations/${integrationId}/versions`, { headers })
      ).json()) as Array<Record<string, unknown>>
      expect(versions).toHaveLength(2)
      const v1Summary = versions.find((v) => v.id === v1Id)!
      const v2Summary = versions.find((v) => v.id === v2Id)!
      expect(v1Summary.status).toBe('active')
      expect(v1Summary.activated_by_id).toBeTruthy()
      expect(v1Summary.activated_at).toBeTruthy()
      expect(v2Summary.status).toBe('draft')
      expect(v2Summary.created_by_id).toBeTruthy()
      expect(v2Summary.exposed_count).toBe(2)

      // ── 7. Activate version 2 → new availability + base_url mirror ─────
      const activateV2 = await request.post(
        `${API}/api-integrations/${integrationId}/versions/${v2Id}/activate`,
        { headers },
      )
      expect(
        activateV2.status(),
        `activate v2 failed: ${activateV2.status()} ${await activateV2.text()}`,
      ).toBe(200)
      const activatedV2 = await activateV2.json()
      expect(activatedV2.active_version_id).toBe(v2Id)
      expect(activatedV2.activated_version.version_number).toBe(2)
      expect(activatedV2.demoted_version?.status).toBe('inactive')
      expect(activatedV2.integration_status).toBe('active')

      const detailAfterV2 = await (
        await request.get(`${API}/api-integrations/${integrationId}`, { headers })
      ).json()
      expect(detailAfterV2.active_version_number).toBe(2)
      expect(detailAfterV2.base_url).toBe('https://api.e2e.example/v2')
      expect(detailAfterV2.active_version?.base_url).toBe('https://api.e2e.example/v2')

      tools = await listTools(request, auth)
      expect(findTool(tools, listToolName)).toBeTruthy()
      const v2ThingTool = findTool(tools, thingToolName)
      expect(v2ThingTool, 'new createThing tool should be visible on v2').toBeTruthy()
      expect(v2ThingTool?.description).toBe('Curated: Creates a thing')
      expect(v2ThingTool?.server_kind).toBe('api')
      expect(v2ThingTool?.server_status).toBe('active')
      expect(v2ThingTool?.availability).toBe('available')
      expect(findTool(tools, createToolName)).toBeUndefined()

      // Sessions are integration-level and unchanged by version switches.
      const sessionsOnV2 = await (
        await request.get(`${API}/api-integrations/${integrationId}/sessions`, { headers })
      ).json()
      expect(sessionsOnV2).toHaveLength(1)
      expect(sessionsOnV2[0].id).toBe(sessionId)

      // ── 8. Rollback to version 1 ───────────────────────────────────────
      const rollback = await request.post(
        `${API}/api-integrations/${integrationId}/versions/${v1Id}/activate`,
        { headers },
      )
      expect(
        rollback.status(),
        `rollback failed: ${rollback.status()} ${await rollback.text()}`,
      ).toBe(200)
      const rolledBack = await rollback.json()
      expect(rolledBack.active_version_id).toBe(v1Id)
      expect(rolledBack.activated_version.version_number).toBe(1)
      expect(rolledBack.activated_version.status).toBe('active')
      expect(rolledBack.demoted_version?.id).toBe(v2Id)
      expect(rolledBack.demoted_version?.status).toBe('inactive')

      const detailAfterRollback = await (
        await request.get(`${API}/api-integrations/${integrationId}`, { headers })
      ).json()
      expect(detailAfterRollback.active_version_number).toBe(1)
      expect(detailAfterRollback.base_url).toBe('https://api.e2e.example/v1')
      expect(detailAfterRollback.active_version?.base_url).toBe('https://api.e2e.example/v1')

      tools = await listTools(request, auth)
      // Stable tool row reused across switches (same id/name).
      expect(findTool(tools, listToolName)?.id).toBe(v1ToolId)
      // Operation only present in v2 is hidden again; no duplicate versions.
      expect(findTool(tools, thingToolName)).toBeUndefined()
      expect(findTool(tools, createToolName)).toBeUndefined()
      const versionsAfterRollback = await (
        await request.get(`${API}/api-integrations/${integrationId}/versions`, { headers })
      ).json()
      expect(versionsAfterRollback).toHaveLength(2)
    } finally {
      // ── 9. Cleanup: delete integration, verify 404, slug reuse ─────────
      if (integrationId) {
        const del = await request.delete(`${API}/api-integrations/${integrationId}`, { headers })
        expect(del.status(), `delete failed: ${del.status()} ${await del.text()}`).toBe(204)
        const gone = await request.get(`${API}/api-integrations/${integrationId}`, { headers })
        expect(gone.status()).toBe(404)

        const recreate = await request.post(`${API}/api-integrations`, {
          headers,
          data: { name: `${name}-reuse`, slug, description: 'slug reuse check' },
        })
        expect(
          recreate.status(),
          `slug reuse create failed: ${recreate.status()} ${await recreate.text()}`,
        ).toBe(201)
        const recreated = await recreate.json()
        const cleanupDelete = await request.delete(
          `${API}/api-integrations/${recreated.id}`,
          { headers },
        )
        expect(cleanupDelete.status()).toBe(204)
      }
    }
  })
})
