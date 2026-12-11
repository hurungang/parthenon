/**
 * E2E journeys for the unified-agent-io-contract change.
 *
 * Mocked API — all calls intercepted via page.route() (no live backend).
 * Journeys: data type editor (child/list + source view), agent contract form
 * (declared result type + conversational fixed markdown), structured launch
 * (repeatable child rows), and envelope result rendering.
 */
import { test, expect, type Page, type Locator } from '@playwright/test'
import { standardSetup, mockApiCatchAllProxyAware } from './_helpers'
import { muiCombobox } from './_agent_panel_world'

const PASSANGER_FIELDS = [
  { name: 'name', description: 'Full name', type: 'string', enum_values: null, required: true, default: null, is_list: false, child_data_type_id: null },
  { name: 'type', description: 'Passenger type', type: 'enum', enum_values: ['adult', 'child', 'infant'], required: true, default: null, is_list: false, child_data_type_id: null },
  { name: 'bags', description: 'Bag count', type: 'number', enum_values: null, required: false, default: null, is_list: false, child_data_type_id: null },
]

const DT_PASSENGER = {
  id: 'dt-passenger', name: 'passenger', slug: 'passenger', description: 'One passenger',
  fields: PASSANGER_FIELDS,
  schema: { type: 'object', properties: { name: { type: 'string' }, type: { type: 'string', enum: ['adult', 'child', 'infant'] }, bags: { type: 'number' } }, required: ['name', 'type'] },
  schema_version: 1, is_guided_representable: true, child_references: [], child_reference_count: 0,
  created_at: '2026-06-01T00:00:00Z', updated_at: '2026-06-01T00:00:00Z',
}

const DT_FLIGHT_REQUEST = {
  id: 'dt-flight', name: 'flight-request', slug: 'flight-request', description: 'A flight booking request',
  fields: [
    { name: 'origin', description: '', type: 'string', enum_values: null, required: true, default: null, is_list: false, child_data_type_id: null },
    { name: 'passengers', description: '', type: 'child', enum_values: null, required: true, default: null, is_list: true, child_data_type_id: 'dt-passenger', child_data_type_slug: 'passenger' },
  ],
  schema: { type: 'object', properties: {} },
  schema_version: 2, is_guided_representable: true, child_reference_count: 1,
  child_references: [{ field_name: 'passengers', child_data_type_id: 'dt-passenger', is_list: true }],
  dependent_parents: [], created_at: '2026-06-02T00:00:00Z', updated_at: '2026-06-02T00:00:00Z',
}

const DT_LEGACY = { ...DT_PASSENGER, id: 'dt-legacy', name: 'OldReport', slug: 'oldreport', is_guided_representable: false, schema: { type: 'object', properties: { note: { type: 'string' } } }, child_reference_count: 0, child_references: [] }

const DATA_TYPES = [DT_PASSENGER, DT_FLIGHT_REQUEST, DT_LEGACY]

const AGENT_TYPED = {
  id: 'at-typed', name: 'FlightRequestIntake', slug: 'flightrequestintake', description: 'Typed intake',
  is_active: true, model_id: 'gpt-4.1', identity_id: null, role_id: null,
  input_type: 'typed', input_schema: null, input_data_type_id: 'dt-passenger',
  output_type: 'typed', output_schema: null, output_data_type_id: 'dt-passenger',
  sop_bindings: [], skill_bindings: [],
  guardrail_max_iterations: 10, guardrail_max_delegation_depth: 3, guardrail_max_delegated_steps: 20,
  guardrail_execution_timeout_seconds: 300, guardrail_token_budget: null,
  created_at: '2026-06-03T00:00:00Z', updated_at: '2026-06-03T00:00:00Z',
}

const AGENT_CONV = { ...AGENT_TYPED, id: 'at-conv', name: 'BookingAssistant', slug: 'bookingassistant', input_type: 'conversation', input_data_type_id: null, output_type: 'markdown', output_data_type_id: null }
const AGENT_LEGACY = { ...AGENT_TYPED, id: 'at-legacy', name: 'LegacyAgent', slug: 'legacyagent', input_type: 'none', input_data_type_id: null, output_type: 'auto', output_data_type_id: null }

const SESSION_ENVELOPE_MARKDOWN = {
  id: 's-1', agent_type_id: 'at-typed', status: 'completed',
  declared_result_type: 'markdown', result_validation_status: 'not_applicable',
  output_data: { envelope_version: 'agent-result/1', status: 'completed', result_type: 'markdown', result: 'Found 5 flights from MEL to SYD.' },
  output_id: null, error_message: null, input_data: { origin: 'MEL' },
}

const SESSION_FAILED = {
  ...SESSION_ENVELOPE_MARKDOWN, id: 's-failed', status: 'failed',
  declared_result_type: 'text', result_validation_status: 'not_applicable',
  output_data: null, error_message: 'Model provider returned 500 after 3 retries',
}

async function trackSessionsPosts(page: Page, bodies: unknown[]) {
  await page.route('**/api/v1/agents/sessions', async (route) => {
    if (route.request().method() === 'POST') {
      bodies.push(route.request().postDataJSON())
      return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ ...SESSION_ENVELOPE_MARKDOWN, id: 's-new' }) })
    }
    return route.continue()
  })
}

/** Standard hermetic world: bootstrap mocks + the registry/agent/launch endpoints. */
async function setupWorld(page: Page, opts: { trackPosts?: unknown[] } = {}) {
  await mockApiCatchAllProxyAware(page)
  await standardSetup(page)

  // Collection endpoint is called with a query string (page/page_size), so match
  // on the path with an optional query — a bare glob would miss `?page=...`.
  await page.route(/\/api\/v1\/data-types(\?.*)?$/, (route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: DATA_TYPES, total: DATA_TYPES.length, page: 1, page_size: 50 }) })
    }
    if (route.request().method() === 'POST') {
      return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(DT_PASSENGER) })
    }
    return route.continue()
  })
  await page.route('**/api/v1/data-types/validate-source', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ valid: true, problems: [] }) }))
  await page.route('**/api/v1/data-types/dt-passenger', (route) => {
    if (route.request().method() === 'DELETE') {
      return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: { error: 'data_type_in_use', parent_data_types: [{ id: 'dt-flight', name: 'flight-request', fields: [{ field_name: 'passengers', is_list: true }] }], referencing_agent_types: [{ id: 'at-typed', name: 'FlightRequestIntake' }] } }) })
    }
    if (route.request().method() === 'PUT') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...DT_PASSENGER, dependent_parents: [{ id: 'dt-flight', name: 'flight-request', fields: [{ field_name: 'passengers', is_list: true }] }] }) })
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...DT_PASSENGER, dependent_parents: [{ id: 'dt-flight', name: 'flight-request', fields: [{ field_name: 'passengers', is_list: true }] }], usage: { referencing_agent_types: [{ id: 'at-typed', name: 'FlightRequestIntake' }] } }) })
  })
  await page.route('**/api/v1/data-types/dt-flight', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(DT_FLIGHT_REQUEST) }))
  await page.route('**/api/v1/data-types/dt-legacy*', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(DT_LEGACY) }))

  await page.route(/\/api\/v1\/agents\/types(\?.*)?$/, (route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([AGENT_TYPED, AGENT_CONV, AGENT_LEGACY]) })
    }
    return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(AGENT_TYPED) })
  })
  for (const ep of ['agents/roles', 'sops', 'skills', 'model-configs']) {
    await page.route(`**/api/v1/${ep}**`, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }))
  }
  if (opts.trackPosts) await trackSessionsPosts(page, opts.trackPosts)
}


/** Navigate using domcontentloaded: this dev server's `load` event can hang on
 * slow module fetches, which never resolves even for pre-existing specs. */
async function gotoApp(page: Page, path: string) {
  await page.goto(path, { waitUntil: 'domcontentloaded', timeout: 90000 })
  await page.waitForTimeout(1500)
}

function rowLocator(page: Page, name: string): Locator {
  return page.locator('tr', { hasText: name })
}

test.describe('Unified IO — data type editor', () => {
  test.beforeEach(async ({ page }) => {
    await setupWorld(page)
    await gotoApp(page, '/admin/data-types')
    await expect(page.getByText('flight-request').first()).toBeVisible({ timeout: 10000 })
  })

  test('registry renders children count, referenced-by and the legacy marker', async ({ page }) => {
    await expect(page.getByText('Children')).toBeVisible()
    await expect(page.getByText('Referenced by')).toBeVisible()
    await expect(page.getByText('Legacy free-text schema · readable')).toBeVisible()
    await expect(page.locator('tr', { hasText: 'flight-request' })).toContainText('passenger')
  })

  test('create a data type with a list-of-child field', async ({ page }) => {
    await page.getByRole('button', { name: 'Create Data Type' }).click()
    await page.getByLabel('Name').fill('TripBooking')
    await page.getByLabel('Slug').fill('tripbooking')
    await page.getByRole('button', { name: 'Add Field' }).click()
    const fieldRow = page.locator('.MuiBox-root', { has: page.getByPlaceholder('Field name') }).last()
    await page.getByPlaceholder('Field name').last().fill('passengers')
    await muiCombobox(page, 'Field Type').last().click()
    await page.getByRole('option', { name: 'Child data type' }).click()
    await muiCombobox(page, 'Child data type').last().click()
    await page.getByRole('option', { name: /passenger/ }).first().click()
    const listSwitch = page.getByRole('switch', { name: 'List' }).last()
    await listSwitch.check()
    await expect(page.getByText('list of passenger').first()).toBeVisible()
    await page.getByTestId('save-data-type').click()
    await expect(page.getByTestId('save-data-type')).toBeHidden({ timeout: 10000 })
  })

  test('schema source tab validates a pasted definition', async ({ page }) => {
    await rowLocator(page, 'passenger').getByRole('button', { name: 'Edit' }).click()
    await page.getByRole('tab', { name: 'Schema source' }).click()
    const source = page.locator('textarea').last()
    await expect(source).toBeVisible()
    const value = await source.inputValue()
    expect(value).toContain('"type": "object"')
    await page.getByRole('button', { name: 'Validate' }).click()
    await expect(page.getByText('Definition is valid.')).toBeVisible({ timeout: 10000 })
    await page.getByRole('button', { name: 'Apply' }).click()
    await page.getByRole('tab', { name: 'Fields' }).click()
    await expect(page.getByText('Resolved schema').first()).toBeVisible()
  })

  test('editing a child-referenced data type warns that consumers are affected', async ({ page }) => {
    await rowLocator(page, /^passenger/).getByRole('button', { name: 'Edit' }).click()
    await expect(page.getByText('This data type has consumers — all of them are affected by any change to this definition.')).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Used as a child by:')).toBeVisible()
    await expect(page.getByText('flight-request')).toBeVisible()
  })

  test('deleting a referenced data type names its dependents', async ({ page }) => {
    await rowLocator(page, 'flight-request').getByRole('button', { name: 'Delete' }).click()
    await expect(page.getByText('Delete Data Type')).toBeVisible()
    await expect(page.getByText('passenger').first()).toBeVisible()
    await expect(page.getByText('FlightRequestIntake')).toBeVisible()
    await page.getByRole('button', { name: 'Cancel' }).click()
  })
})

test.describe('Unified IO — agent contract form', () => {
  test.beforeEach(async ({ page }) => {
    await setupWorld(page)
    await gotoApp(page, '/agents')
    await expect(page.getByRole('button', { name: 'Create Agent Type' })).toBeVisible({ timeout: 10000 })
  })

  test('typed input and typed result enforce their data-type contracts', async ({ page }) => {
    await page.getByRole('button', { name: 'Create Agent Type' }).click()
    await muiCombobox(page, 'Input Type').click()
    await page.getByRole('option', { name: 'Typed Arguments' }).click()
    await expect(page.getByText('The typed input requires an input data type.')).toBeVisible()
    await muiCombobox(page, 'Input Data Type').click()
    await page.getByRole('option', { name: /passenger/ }).first().click()
    await expect(page.getByText('The typed input requires an input data type.')).toBeHidden()
    await expect(page.getByText(/contract preview/i).first()).toBeVisible()
    await page.getByRole('radio', { name: 'Typed (data type)' }).check()
    await expect(page.getByText('The Typed result type requires an output data type.')).toBeVisible()
    await muiCombobox(page, 'Output Data Type').click()
    await page.getByRole('option', { name: /passenger/ }).first().click()
    await expect(page.getByText('The Typed result type requires an output data type.')).toBeHidden()
    await expect(page.getByText('Scriptable boundary').first()).toBeVisible()
  })

  test('conversational agents fix the result type to markdown with no selector', async ({ page }) => {
    await page.getByRole('button', { name: 'Create Agent Type' }).click()
    await muiCombobox(page, 'Input Type').click()
    await page.getByRole('option', { name: 'Conversational' }).click()
    const note = page.getByTestId('conversational-result-note')
    await expect(note).toBeVisible()
    await expect(note).toContainText('Markdown — automatic')
    await expect(page.getByRole('radio', { name: 'Typed (data type)' })).toHaveCount(0)
    await expect(page.getByRole('radio', { name: 'Plain text' })).toHaveCount(0)
  })

  test('legacy auto agent opens as plain text with the legacy note', async ({ page }) => {
    const legacyRow = page.locator('tr', { hasText: 'LegacyAgent' })
    await legacyRow.getByRole('button', { name: 'Edit' }).click()
    await expect(page.getByText('no longer selectable')).toBeVisible()
    await expect(page.getByRole('radio', { name: 'Plain text' })).toBeChecked()
    await expect(page.getByRole('radio', { name: 'Typed (data type)' })).toBeVisible()
    await expect(legacyRow.getByText('Text')).toBeVisible()
  })

  test('conversational legacy auto agent reads as markdown', async ({ page }) => {
    const convRow = page.locator('tr', { hasText: 'BookingAssistant' })
    await convRow.getByRole('button', { name: 'Edit' }).click()
    await expect(page.getByTestId('conversational-result-note')).toBeVisible()
    await expect(convRow.getByText('Markdown').first()).toBeVisible()
  })
})

test.describe('Unified IO — structured launch', () => {
  test('repeatable child rows block an invalid launch and submit a valid one', async ({ page }) => {
    const postBodies: unknown[] = []
    await setupWorld(page, { trackPosts: postBodies })
    await gotoApp(page, '/agents')
    const typedRow = page.locator('tr', { hasText: 'FlightRequestIntake' })
    await typedRow.getByRole('button', { name: 'Run Agent' }).click()
    await expect(page.getByText(/Structured input — passenger contract/)).toBeVisible({ timeout: 10000 })

    // One empty row exists: required child list blocks the launch.
    await page.getByRole('button', { name: 'Launch' }).click()
    await expect(page.getByText('This field is required.').first()).toBeVisible()
    expect(postBodies).toHaveLength(0)

    // Fill row 1 (name + enum type) and add a second row.
    await page.getByPlaceholder(/name/i).first().fill('Jane Doe')
    await page.getByRole('button', { name: 'Add row' }).click()
    const removeButtons = page.getByRole('button', { name: 'Remove row' })
    await expect(removeButtons).toHaveCount(2)
    await removeButtons.last().click()
    await expect(removeButtons).toHaveCount(1)

    await page.getByRole('button', { name: 'Launch' }).click()
    await expect(postBodies.length).toBeGreaterThan(0)
    const body = postBodies[0] as { input_data?: Record<string, unknown> }
    const passengers = (body.input_data ?? {})['passengers']
    expect(Array.isArray(passengers)).toBeTruthy()
    expect((passengers as { name: string }[])[0]?.name).toBe('Jane Doe')
  })
})

test.describe('Unified IO — envelope result rendering', () => {
  test('markdown delegated result shows the badge and the semantic-step hint', async ({ page }) => {
    await setupWorld(page)
    await page.route('**/api/v1/agents/sessions/s-1/logs', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }))
    await page.route('**/api/v1/agents/sessions/s-1', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SESSION_ENVELOPE_MARKDOWN) }))
    await gotoApp(page, '/agents/sessions/s-1')
    await expect(page.getByRole('heading', { name: 'Result' })).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Markdown').first()).toBeVisible()
    await expect(page.getByText('Semantic step — not scriptable')).toBeVisible()
    await expect(page.getByText('Found 5 flights from MEL to SYD.')).toBeVisible()
  })

  test('a failed run renders the failure reason without a result payload', async ({ page }) => {
    await setupWorld(page)
    await page.route('**/api/v1/agents/sessions/s-failed/logs', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }))
    await page.route('**/api/v1/agents/sessions/s-failed', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SESSION_FAILED) }))
    await gotoApp(page, '/agents/sessions/s-failed')
    await expect(page.getByText('Model provider returned 500 after 3 retries')).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Found 5 flights')).toHaveCount(0)
  })
})
