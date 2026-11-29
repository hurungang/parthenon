/**
 * Real-backend integration for the unified-agent-io-contract change.
 *
 * Required by the change-lifecycle DB-change policy: at least one E2E variant
 * must hit the REAL backend (no mocks). Skipped unless REAL_API_TOKEN is
 * provided and a live backend answers on :8000 — a skip is a skip, never a pass.
 */
import { test, expect } from '@playwright/test'

const API = process.env.REAL_API_BASE_URL || 'http://localhost:8000/api/v1'
const TOKEN = process.env.REAL_API_TOKEN

test.describe('Real Backend Integration - unified-agent-io-contract', () => {
  test.skip(!TOKEN, 'Requires REAL_API_TOKEN and a running backend')

  test('data type CRUD round-trips the canonical definition against the real database', async ({ request }) => {
    const name = `e2e-io-${Date.now()}`
    const schema = {
      type: 'object',
      properties: {
        name: { type: 'string', description: 'Full name' },
        type: { type: 'string', enum: ['adult', 'child', 'infant'] },
        bags: { type: 'number' },
      },
      required: ['name', 'type'],
    }

    // Create from a canonical definition (source mode).
    const create = await request.post(`${API}/data-types`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
      data: { name, slug: name, description: 'e2e canonical definition', schema },
    })
    expect(create.ok(), `create failed: ${create.status()} ${await create.text()}`).toBeTruthy()
    const created = await create.json()
    expect(created.id).toBeTruthy()
    expect(created.schema?.properties?.name).toBeTruthy()
    expect(created.is_guided_representable).toBe(true)

    // Detail read carries the same canonical definition + no child references.
    const detail = await request.get(`${API}/data-types/${created.id}`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
    })
    expect(detail.ok()).toBeTruthy()
    const row = await detail.json()
    expect(row.schema_version).toBeGreaterThanOrEqual(1)
    expect(row.child_reference_count).toBe(0)

    // Source validation returns no problems for a good definition.
    const validate = await request.post(`${API}/data-types/validate-source`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
      data: { schema },
    })
    expect(validate.ok()).toBeTruthy()
    expect((await validate.json()).valid).toBe(true)

    // Cleanup: an unreferenced data type deletes successfully.
    const del = await request.delete(`${API}/data-types/${created.id}`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
    })
    expect([200, 204]).toContain(del.status())
  })
})
