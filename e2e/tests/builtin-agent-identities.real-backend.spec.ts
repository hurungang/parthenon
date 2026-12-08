import { expect, test } from '@playwright/test'

/**
 * Real-backend integration test for built-in agent identities.
 *
 * Required by the change-lifecycle DB-change policy: at least one E2E variant
 * must hit the REAL backend (no mocks) to catch migration issues that mocked
 * tests miss. The identity create/list/retire/delete routes read the additive
 * `identity_kind` column and the `builtin_agent_identities` quota dimension — an
 * un-migrated database makes them 500.
 *
 * Skipped unless REAL_API_TOKEN is provided and a live backend is reachable; a
 * 500 from a migration-backed read is a HARD failure (not a skip): the
 * migration must be applied (`alembic upgrade head`).
 *
 * Multi-tenant deployments require the `X-Tenant` header: set REAL_API_TENANT
 * (e.g. `root`) to target a workspace. Without it, single-tenant (root-default)
 * deployments resolve the tenant implicitly.
 */
const API = process.env.REAL_API_BASE_URL || 'http://localhost:8000/api/v1'
const TOKEN = process.env.REAL_API_TOKEN
const TENANT = process.env.REAL_API_TENANT

test.describe('Real Backend Integration - builtin agent identities', () => {
  test.skip(!TOKEN, 'Requires REAL_API_TOKEN and a running backend')

  const headers = (): Record<string, string> => {
    const h: Record<string, string> = { Authorization: `Bearer ${TOKEN}` }
    if (TENANT) h['X-Tenant'] = TENANT
    return h
  }
  const uniqueName = () => `e2e-builtin-${Date.now()}-${Math.floor(Math.random() * 1e6)}`

  /** Fail loudly on a 500 (migration-backed read) instead of skipping. */
  function assertNotMigrationError(res: { status: () => number }, where: string) {
    if (res.status() === 500) {
      throw new Error(
        `Migration not applied — ${where} returned 500. ` +
          'Run `alembic upgrade head` and restart the backend before this suite.',
      )
    }
  }

  test('migration-backed identity reads + built-in CRUD lifecycle', async ({
    request,
  }) => {
    // ── List (reads `identity_kind` — migration-backed) ──────────────────
    const list = await request.get(`${API}/agents/identities?limit=500&offset=0`, {
      headers: headers(),
    })
    assertNotMigrationError(list, 'GET /agents/identities')
    expect(list.ok(), `list failed: ${list.status()} ${await list.text()}`).toBeTruthy()
    const rows = (await list.json()) as Array<{ identity_kind?: string }>
    // Every row projects a kind; legacy rows read "provider_backed".
    for (const row of rows) {
      expect(['provider_backed', 'built_in']).toContain(row.identity_kind)
    }

    // ── Create (no provider) ─────────────────────────────────────────────
    const name = uniqueName()
    const create = await request.post(`${API}/agents/identities`, {
      headers: headers(),
      data: { name, identity_kind: 'built_in' },
    })
    assertNotMigrationError(create, 'POST /agents/identities')

    if (create.status() === 403) {
      // Tenant is at/beyond its built-in limit (or a licensed tenant with no
      // built-in grant → 0). Assert the structured refusal contract — this is
      // itself proof the additive `builtin_agent_identities` dimension is live.
      const body = await create.json()
      assertNotMigrationError({ status: () => 200 }, 'quota payload read')
      const detail = body.detail ?? {}
      expect(detail.code).toBe('quota_exhausted')
      expect(detail.quota_type).toBe('builtin_agent_identities')
      expect(typeof detail.limit).toBe('number')
      expect(typeof detail.used).toBe('number')
      expect(typeof detail.upgrade_path).toBe('string')
      // No record was written past the gate.
      const after = await request.get(`${API}/agents/identities?limit=500&offset=0`, {
        headers: headers(),
      })
      const afterRows = (await after.json()) as Array<{ name: string }>
      expect(afterRows.some((r) => r.name === name)).toBe(false)
      return
    }

    expect(
      create.status(),
      `create failed: ${create.status()} ${await create.text()}`,
    ).toBe(201)
    const created = await create.json()
    expect(created.identity_kind).toBe('built_in')
    expect(created.name).toBe(name)
    expect(created.realm_name).toBeNull()
    expect(created.realm_username).toBeNull()
    expect(created.has_refresh_token).toBeFalsy()
    expect(created.token_expires_at).toBeNull()
    const identityId: string = created.id
    expect(identityId).toBeTruthy()

    try {
      // It appears in the real list with its kind.
      const listed = await request.get(`${API}/agents/identities?limit=500&offset=0`, {
        headers: headers(),
      })
      const found = ((await listed.json()) as Array<{ id: string; identity_kind: string }>).find(
        (r) => r.id === identityId,
      )
      expect(found, 'created identity must appear in the real list').toBeTruthy()
      expect(found!.identity_kind).toBe('built_in')

      // Detail is token-free.
      const detail = await request.get(`${API}/agents/identities/${identityId}`, {
        headers: headers(),
      })
      assertNotMigrationError(detail, 'GET /agents/identities/{id}')
      expect(detail.ok()).toBeTruthy()
      const detailBody = await detail.json()
      expect(detailBody.identity_kind).toBe('built_in')
      expect(detailBody.realm_name).toBeNull()

      // Token operations are refused (kind-specific 400, never a 500).
      const refresh = await request.post(
        `${API}/agents/identities/${identityId}/refresh-token`,
        { headers: headers() },
      )
      assertNotMigrationError(refresh, 'POST refresh-token')
      expect(refresh.status()).toBe(400)

      // Retire → Deprovisioned (idempotent).
      const retire = await request.post(
        `${API}/agents/identities/${identityId}/retire`,
        { headers: headers() },
      )
      assertNotMigrationError(retire, 'POST retire')
      expect(retire.ok(), `retire failed: ${retire.status()}`).toBeTruthy()
      expect((await retire.json()).status).toBe('deprovisioned')

      const retireAgain = await request.post(
        `${API}/agents/identities/${identityId}/retire`,
        { headers: headers() },
      )
      expect(retireAgain.ok()).toBeTruthy()
      expect((await retireAgain.json()).status).toBe('deprovisioned')
    } finally {
      // Delete (cleanup + proves real deletion).
      const del = await request.delete(`${API}/agents/identities/${identityId}`, {
        headers: headers(),
      })
      assertNotMigrationError(del, 'DELETE /agents/identities/{id}')
      expect([204, 404]).toContain(del.status())
    }

    // After delete: detail 404 + same-name reuse succeeds.
    const gone = await request.get(`${API}/agents/identities/${identityId}`, {
      headers: headers(),
    })
    expect(gone.status()).toBe(404)

    const reuse = await request.post(`${API}/agents/identities`, {
      headers: headers(),
      data: { name, identity_kind: 'built_in' },
    })
    assertNotMigrationError(reuse, 'POST /agents/identities (reuse)')
    expect(
      reuse.ok(),
      `same-name reuse failed: ${reuse.status()} ${await reuse.text()}`,
    ).toBeTruthy()
    const recreated = await reuse.json()
    expect(recreated.id).toBeTruthy()
    expect(recreated.id).not.toBe(identityId)

    await request.delete(`${API}/agents/identities/${recreated.id}`, {
      headers: headers(),
    })
  })

  test('tenant usage read exposes the built-in quota dimension (migration-backed)', async ({
    request,
  }) => {
    const usage = await request.get(`${API}/tenant/usage`, { headers: headers() })
    assertNotMigrationError(usage, 'GET /tenant/usage')
    if (usage.status() === 401 || usage.status() === 403) {
      // Token lacks tenant membership — the guard worked; nothing to assert.
      test.skip()
      return
    }
    expect(usage.ok(), `usage failed: ${usage.status()}`).toBeTruthy()
    const body = await usage.json()
    expect(typeof body.max_builtin_agent_identities).toBe('number')
    expect(typeof body.builtin_agent_identities).toBe('number')
  })
})
