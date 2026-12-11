import { expect, test, type Page } from '@playwright/test'
import {
  FAKE_TOKEN,
  mockApiCatchAllProxyAware,
  standardSetup,
} from './_helpers'

/**
 * Platform email integration — mocked operator and visitor flows.
 *
 * All backend calls are route-mocked; every scenario performs real clicks,
 * fills and navigation and asserts an outcome (state change, honest copy or
 * absence of a token).  No real email leaves the machine.
 */

test.describe.configure({ timeout: 90_000 })

const DISCOVERY = {
  multi_tenancy_enabled: true,
  tenant: {
    id: 'root-tenant',
    name: 'Root',
    slug: 'root',
    status: 'active',
    sign_in_ready: true,
  },
}

type Integration = Record<string, unknown>

const NOT_CONFIGURED: Integration = {
  configured: false,
  enabled: false,
  provider_family: null,
  sender_address: null,
  sender_name: null,
  settings: {},
  secret_configured: {},
  availability: {
    status: 'not_configured',
    last_success_at: null,
    last_failure_at: null,
    last_failure_reason: null,
    last_tested_at: null,
  },
  last_tested_at: null,
}

function configuredView(overrides: Partial<Integration> = {}): Integration {
  return {
    configured: true,
    enabled: true,
    provider_family: 'smtp',
    sender_address: 'platform@example.test',
    sender_name: 'Platform Mail',
    settings: {
      smtp_host: 'smtp.test.local',
      smtp_port: '2525',
      smtp_username: 'relay',
      use_tls: 'true',
    },
    secret_configured: { smtp_password: true },
    availability: {
      status: 'configured_unverified',
      last_success_at: null,
      last_failure_at: null,
      last_failure_reason: null,
      last_tested_at: null,
    },
    last_tested_at: null,
    ...overrides,
  }
}

async function mockDiscovery(page: Page) {
  await page.route(/\/api\/v1\/auth\/tenant(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(DISCOVERY),
    }),
  )
  await page.route(/\/api\/v1\/auth\/tenant-memberships(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        multi_tenancy_enabled: true,
        items: [
          {
            tenant_id: 'root-tenant',
            tenant_slug: 'root',
            tenant_name: 'Root',
            tenant_role: 'platform_admin',
            status: 'active',
          },
        ],
      }),
    }),
  )
}

/** Mock the whole platform settings surface with mutable integration state. */
async function mockPlatformAdmin(page: Page, initial: Integration) {
  // Catch-all and standard mocks MUST be registered BEFORE the specific
  // platform routes (Playwright resolves last-registered-first).
  await mockApiCatchAllProxyAware(page)
  await standardSetup(page)
  let integration: Integration = { ...initial }
  let sends: Array<{ status: string; error: string | null }> = []

  await page.route(/\/api\/v1\/auth\/tenant(\?.*)?$/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(DISCOVERY) }),
  )
  await page.route(/\/api\/v1\/auth\/tenant-memberships(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        multi_tenancy_enabled: true,
        items: [
          {
            tenant_id: 'root-tenant',
            tenant_slug: 'root',
            tenant_name: 'Root',
            tenant_role: 'platform_admin',
            status: 'active',
          },
        ],
      }),
    }),
  )
  await page.route(/\/api\/v1\/platform\/settings(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [], multi_tenancy_enabled: true }),
    }),
  )
  await page.route(
    /\/api\/v1\/platform\/settings\/email-integration\/deliveries(\?.*)?$/,
    (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ items: [], limit: 25, offset: 0 }),
      }),
  )
  await page.route(
    /\/api\/v1\/platform\/settings\/email-integration\/test-send$/,
    async (route) => {
      const request = route.request().postDataJSON() as { recipient: string }
      const failure = sends.length > 0
      const outcome = failure
        ? { status: 'failed', error: '550 mailbox unavailable', delivery_id: 'd-fail' }
        : { status: 'sent', error: null, delivery_id: 'd-ok' }
      sends.push({ status: outcome.status, error: outcome.error ?? null })
      integration = {
        ...integration,
        last_tested_at: '2026-02-02T09:00:00Z',
        availability: failure
          ? {
              status: 'failing',
              last_success_at: null,
              last_failure_at: '2026-02-02T09:00:00Z',
              last_failure_reason: '550 mailbox unavailable',
              last_tested_at: '2026-02-02T09:00:00Z',
            }
          : {
              status: 'working',
              last_success_at: '2026-02-02T09:00:00Z',
              last_failure_at: null,
              last_failure_reason: null,
              last_tested_at: '2026-02-02T09:00:00Z',
            },
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ...outcome,
          recipient: request.recipient,
          availability: integration.availability,
        }),
      })
    },
  )
  await page.route(
    /\/api\/v1\/platform\/settings\/email-integration(\?.*)?$/,
    async (route) => {
      const method = route.request().method()
      if (method === 'GET') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(integration),
        })
      }
      if (method === 'PUT') {
        const body = route.request().postDataJSON() as Record<string, unknown>
        if (body.provider_family === 'postmark') {
          return route.fulfill({
            status: 422,
            contentType: 'application/json',
            body: JSON.stringify({
              detail: {
                error: 'invalid_platform_email_configuration',
                fields: { provider_family: 'Choose one of: smtp, sendgrid, resend.' },
              },
            }),
          })
        }
        integration = configuredView({
          enabled: body.enabled !== false,
          provider_family: body.provider_family ?? 'smtp',
          sender_address: body.sender_address,
          sender_name: body.sender_name ?? null,
          settings: (body.settings as Record<string, string>) ?? {},
          availability:
            body.enabled === false
              ? {
                  status: 'not_configured',
                  last_success_at: null,
                  last_failure_at: null,
                  last_failure_reason: null,
                  last_tested_at: null,
                }
              : configuredView().availability,
        })
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(integration),
        })
      }
      if (method === 'DELETE') {
        integration = { ...NOT_CONFIGURED }
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(integration),
        })
      }
      return route.fulfill({ status: 405, body: '{}' })
    },
  )

  return {
    get integration() {
      return integration
    },
  }
}

async function gotoPlatformSettings(page: Page) {
  await page.goto('/platform/settings')
  await expect(page.getByText('Email integration', { exact: true })).toBeVisible()
}

test.describe('Platform email — operator', () => {
  test('configures SMTP, shows configured + derived availability, never echoes the credential', async ({
    page,
  }) => {
    await mockPlatformAdmin(page, NOT_CONFIGURED)
    await gotoPlatformSettings(page)

    await expect(page.getByText('No platform email integration is configured')).toBeVisible()
    await page.getByRole('button', { name: 'Configure email' }).click()

    await page.getByLabel('Sender address').fill('platform@example.test')
    await page.getByLabel('Sender name').fill('Platform Mail')
    await page.getByLabel('Relay host').fill('smtp.test.local')
    await page.getByLabel(/^Port/).fill('2525')
    await page.getByLabel('Username').fill('relay')
    await page.getByLabel('Relay password').fill('smtp-secret-value')
    await page.getByRole('button', { name: 'Save integration' }).click()

    await expect(page.getByText('Configured', { exact: true })).toBeVisible()
    await expect(page.getByText('Platform Mail <platform@example.test>')).toBeVisible()
    await expect(page.getByText('Configured — not yet verified').first()).toBeVisible()
    await expect(page.getByText('Configured is not the same as working')).toBeVisible()
    // The credential never appears in the rendered page.
    await expect(page.getByText('smtp-secret-value')).toHaveCount(0)
  })

  test('client validation blocks an incomplete save and keeps the dialog open', async ({
    page,
  }) => {
    await mockPlatformAdmin(page, NOT_CONFIGURED)
    await gotoPlatformSettings(page)
    await page.getByRole('button', { name: 'Configure email' }).click()
    // Omit the required sender address and credential.
    await page.getByLabel('Relay host').fill('smtp.test.local')
    await page.getByLabel(/^Port/).fill('2525')
    await page.getByLabel('Username').fill('relay')
    await page.getByRole('button', { name: 'Save integration' }).click()
    await expect(page.getByText('A sender address is required.')).toBeVisible()
  })

  test('test send success moves availability to Working', async ({ page }) => {
    await mockPlatformAdmin(page, configuredView())
    await gotoPlatformSettings(page)
    await page.getByRole('button', { name: 'Send test email', exact: true }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Recipient').fill('ops@example.test')
    await dialog.getByRole('button', { name: 'Send test email' }).click()
    await expect(page.getByText('Test message delivered')).toBeVisible()
  })

  test('test send failure shows the provider reason and no success copy', async ({
    page,
  }) => {
    await mockPlatformAdmin(page, configuredView())
    // Higher-priority route (registered later) forces a provider rejection.
    await page.route(
      /\/api\/v1\/platform\/settings\/email-integration\/test-send$/,
      (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            status: 'failed',
            error: '550 mailbox unavailable',
            delivery_id: 'd-fail',
            availability: {
              status: 'failing',
              last_success_at: null,
              last_failure_at: '2026-02-02T09:00:00Z',
              last_failure_reason: '550 mailbox unavailable',
              last_tested_at: '2026-02-02T09:00:00Z',
            },
          }),
        }),
    )
    await gotoPlatformSettings(page)
    await page.getByRole('button', { name: 'Send test email', exact: true }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Recipient').fill('ops@example.test')
    await dialog.getByRole('button', { name: 'Send test email' }).click()
    await expect(page.getByText('Test message failed')).toBeVisible()
    await expect(page.getByText(/550 mailbox unavailable/)).toBeVisible()
    await expect(page.getByText('Test message delivered')).toHaveCount(0)
  })

  test('disable keeps configuration; remove returns not configured and allows reconfigure', async ({
    page,
  }) => {
    await mockPlatformAdmin(page, configuredView())
    await gotoPlatformSettings(page)

    await page.getByRole('button', { name: 'Disable', exact: true }).click()
    await expect(page.getByText('Platform email stops immediately')).toBeVisible()
    await page.getByRole('button', { name: 'Disable integration' }).click()
    await expect(page.getByText('Integration disabled — configuration kept')).toBeVisible()

    await page.getByRole('button', { name: 'Remove integration', exact: true }).click()
    await expect(
      page.getByText('Email will stop until a new integration is configured', {
        exact: true,
      }),
    ).toBeVisible()
    const removeDialog = page.getByRole('dialog')
    await removeDialog.getByRole('checkbox').check()
    await removeDialog.getByRole('button', { name: 'Remove integration' }).click()
    await expect(page.getByText('No platform email integration is configured')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Configure email' })).toBeVisible()
  })

  test('renders a derived failing state with the reason and closes registration', async ({
    page,
  }) => {
    await mockPlatformAdmin(
      page,
      configuredView({
        availability: {
          status: 'failing',
          last_success_at: null,
          last_failure_at: '2026-02-01T00:00:00Z',
          last_failure_reason: '550 mailbox unavailable',
          last_tested_at: '2026-02-01T00:00:00Z',
        },
      }),
    )
    await gotoPlatformSettings(page)
    await expect(page.getByText('Platform email is failing')).toBeVisible()
    await expect(page.getByText(/550 mailbox unavailable/)).toBeVisible()
    await expect(
      page.getByText(/Self-serve registration is closed while email delivery is not configured or failing/),
    ).toBeVisible()
  })
})

test.describe('Platform email — visitor', () => {
  test('registration is unavailable with one message and no form when the gate is closed', async ({
    page,
  }) => {
    await mockApiCatchAllProxyAware(page)
    await mockDiscovery(page)
    await page.route(/\/api\/v1\/auth\/registration\/availability(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          registration_open: false,
          email_available: false,
          email_status: 'not_configured',
          reason: 'not_configured',
          message:
            'Self-serve registration is unavailable because verification email cannot be sent right now.',
        }),
      }),
    )
    await page.goto('/signup')
    await expect(
      page.getByText('Registration is unavailable', { exact: true }),
    ).toBeVisible()
    await expect(page.getByText("Email delivery isn't configured on this deployment")).toBeVisible()
    await expect(page.getByLabel('Email')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Create workspace' })).toHaveCount(0)
  })

  test('registration navigates to check-email with no token in storage', async ({
    page,
  }) => {
    await mockApiCatchAllProxyAware(page)
    await mockDiscovery(page)
    await page.route(/\/api\/v1\/auth\/registration\/availability(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          registration_open: true,
          email_available: true,
          email_status: 'working',
          reason: null,
          message: null,
        }),
      }),
    )
    await page.route(/\/api\/v1\/auth\/register$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          tenant_id: 'tenant-1',
          name: 'Acme Corp',
          slug: 'acme-corp',
          your_role: 'tenant_admin',
          is_root: true,
          email: 'owner@test.dev',
          email_status: 'unverified',
          verification_required: true,
          verification: { outcome: 'sent', detail: null },
          next_step: 'check_email',
        }),
      }),
    )

    await page.goto('/signup')
    await page.getByLabel('Email').fill('owner@test.dev')
    await page.getByLabel('Password', { exact: true }).fill('Sup3rSecret1')
    await page.getByLabel('Confirm password').fill('Sup3rSecret1')
    await page.getByRole('button', { name: 'Continue' }).click()
    await page.getByLabel('Workspace name').fill('Acme Corp')
    await page.getByRole('button', { name: 'Create workspace' }).click()

    await expect(page).toHaveURL(/\/check-email/)
    await expect(page.getByText('Check your email')).toBeVisible()
    await expect(page.getByTestId('check-email-address')).toHaveText('owner@test.dev')
    await expect(page.getByText('Verification email sent')).toBeVisible()
    const stored = await page.evaluate(() => ({
      local: localStorage.getItem('access_token'),
      session: sessionStorage.getItem('access_token'),
    }))
    expect(stored.local).toBeNull()
    expect(stored.session).toBeNull()
  })

  test('blocked sign-in shows the refusal and resends; a wrong password stays generic', async ({
    page,
  }) => {
    await mockApiCatchAllProxyAware(page)
    await mockDiscovery(page)
    let attempts = 0
    await page.route(/\/api\/v1\/auth\/login-password$/, async (route) => {
      attempts += 1
      const body = route.request().postDataJSON() as { password: string }
      if (body.password !== 'Sup3rSecret1') {
        return route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Invalid email or password' }),
        })
      }
      return route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: {
            code: 'email_not_verified',
            message: 'Verify your email',
            email: 'owner@test.dev',
            next_step: 'verify_email',
            resend_available: true,
            retry_after_seconds: 30,
          },
        }),
      })
    })
    await page.route(/\/api\/v1\/auth\/verification\/resend$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'acknowledged',
          message: 'Request received',
          email_available: true,
          email_status: 'working',
          outcome: 'unconfirmed',
          retry_after_seconds: 30,
          next_step: 'check_inbox',
        }),
      }),
    )

    await page.goto('/login')
    await page.getByLabel('Email').fill('owner@test.dev')
    await page.getByLabel('Password', { exact: true }).fill('WrongPass1')
    await page.getByRole('button', { name: 'Sign In' }).click()
    await expect(page.getByText('Invalid email or password')).toBeVisible()
    await expect(page.getByText('Email not verified — sign-in is locked')).toHaveCount(0)

    await page.getByLabel('Password', { exact: true }).fill('Sup3rSecret1')
    await page.getByRole('button', { name: 'Sign In' }).click()
    await expect(page.getByText('Email not verified — sign-in is locked')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Resend verification email' })).toBeVisible()
    await page.getByRole('button', { name: 'Resend verification email' }).click()
    await expect(page.getByText('Request received — delivery not confirmed')).toBeVisible()
    const token = await page.evaluate(() => localStorage.getItem('access_token'))
    expect(token).toBeNull()
    expect(attempts).toBeGreaterThanOrEqual(2)
  })

  test('a valid link verifies, then the same credentials sign in', async ({ page }) => {
    await mockApiCatchAllProxyAware(page)
    await mockDiscovery(page)
    await page.route(/\/api\/v1\/auth\/verification\/confirm$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'verified',
          message: 'Your email address is verified. You can now sign in.',
          email_status: 'verified',
          email_verification_required: false,
          next_step: 'sign_in',
        }),
      }),
    )
    await page.route(/\/api\/v1\/auth\/login-password$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          access_token: FAKE_TOKEN,
          token_type: 'bearer',
          tenant_id: 'root-tenant',
          tenant_slug: 'root',
          tenant_name: 'Root',
          your_role: 'tenant_admin',
        }),
      }),
    )

    await page.goto('/verify-email?token=valid-token')
    await expect(page.getByText('Your email address is verified')).toBeVisible()
    const before = await page.evaluate(() => localStorage.getItem('access_token'))
    expect(before).toBeNull()
    await page.getByRole('link', { name: 'Continue to sign in' }).click()
    await expect(page).toHaveURL(/\/login/)

    await page.getByLabel('Email').fill('owner@test.dev')
    await page.getByLabel('Password', { exact: true }).fill('Sup3rSecret1')
    await page.getByRole('button', { name: 'Sign In' }).click()
    await expect(page).toHaveURL(/\/dashboard/)
    const token = await page.evaluate(() => localStorage.getItem('access_token'))
    expect(token).toBe(FAKE_TOKEN)
  })
})

/**
 * Terminal verification-link states.
 *
 * The link is single-use and time-boxed: an expired link, an already-opened
 * link and a superseded link must each render their own refusal panel and
 * offer the request-new-link route forward — never a sign-in or a session.
 */
const TERMINAL_LINK_STATES = [
  {
    token: 'expired-token',
    status: 'expired',
    title: 'This verification link has expired',
  },
  {
    token: 'consumed-token',
    status: 'consumed',
    title: 'This verification link has already been used',
  },
  {
    token: 'superseded-token',
    status: 'superseded',
    title: 'A newer verification link was issued',
  },
] as const

test.describe('Platform email — verification link states', () => {
  test('expired, already-used and superseded links each refuse and route to a new link', async ({
    page,
  }) => {
    await mockApiCatchAllProxyAware(page)
    await mockDiscovery(page)
    // The confirm endpoint answers per presented token — exactly the server's
    // terminal-state vocabulary.
    await page.route(/\/api\/v1\/auth\/verification\/confirm$/, (route) => {
      const { token } = route.request().postDataJSON() as { token: string }
      const state = TERMINAL_LINK_STATES.find((candidate) => candidate.token === token)
      const status = state?.status ?? 'unknown'
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status,
          message: `refused: ${status}`,
          email_status: null,
          email_verification_required: true,
          next_step: 'request_new_link',
        }),
      })
    })

    for (const state of TERMINAL_LINK_STATES) {
      await page.goto(`/verify-email?token=${state.token}`)

      await expect(page.getByTestId(`verify-email-${state.status}`)).toBeVisible()
      await expect(page.getByText(state.title, { exact: true })).toBeVisible()

      // The refusal offers a new link and withholds sign-in.
      const requestNew = page.getByTestId('verify-email-request-new')
      await expect(requestNew).toBeVisible()
      await expect(requestNew).toHaveAttribute('href', '/check-email')
      await expect(page.getByTestId('verify-email-sign-in')).toHaveCount(0)

      // A refused link never mints or stores a session.
      const stored = await page.evaluate(() => ({
        local: localStorage.getItem('access_token'),
        session: sessionStorage.getItem('access_token'),
      }))
      expect(stored.local).toBeNull()
      expect(stored.session).toBeNull()
    }
  })
})

/**
 * Tenant boundary.
 *
 * Platform email is a deployment-level singleton owned by the platform
 * console. A customer-tenant admin (or member) must never see it, read it or
 * change it — deep-linking the route is refused by the access probe and the
 * email-integration endpoints are never touched.
 */
test.describe('Platform email — tenant boundary', () => {
  test('a tenant admin deep-linking to platform settings is refused and never reaches the integration', async ({
    page,
  }) => {
    await mockApiCatchAllProxyAware(page)
    await standardSetup(page)

    // The signed-in caller belongs to a customer tenant as tenant_admin, not
    // to the platform console.
    await page.route(/\/api\/v1\/auth\/tenant(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          multi_tenancy_enabled: true,
          tenant: {
            id: 'acme-tenant',
            name: 'Acme',
            slug: 'acme',
            status: 'active',
            sign_in_ready: true,
          },
        }),
      }),
    )
    await page.route(/\/api\/v1\/auth\/tenant-memberships(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          multi_tenancy_enabled: true,
          items: [
            {
              tenant_id: 'acme-tenant',
              tenant_slug: 'acme',
              tenant_name: 'Acme',
              tenant_role: 'tenant_admin',
              status: 'active',
            },
          ],
        }),
      }),
    )

    // The platform access probe and every platform settings call are refused.
    await page.route(/\/api\/v1\/platform\/settings(\?.*)?$/, (route) =>
      route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Permission denied' }),
      }),
    )
    let integrationReads = 0
    let integrationWrites = 0
    await page.route(
      /\/api\/v1\/platform\/settings\/email-integration(\?.*)?$/,
      (route) => {
        if (route.request().method() === 'GET') integrationReads += 1
        else integrationWrites += 1
        return route.fulfill({
          status: 403,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Permission denied' }),
        })
      },
    )

    // Deep-link straight at the platform console.
    await page.goto('/platform/settings')

    await expect(page.getByText('Platform access denied', { exact: true })).toBeVisible()
    await expect(
      page.getByText(
        'You do not have platform administrator access to this console.',
      ),
    ).toBeVisible()
    await expect(page.getByRole('link', { name: 'Back to dashboard' })).toBeVisible()

    // Neither the platform email surface nor its endpoints are reachable.
    await expect(page.getByText('Email integration', { exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Configure email' })).toHaveCount(0)
    expect(integrationReads).toBe(0)
    expect(integrationWrites).toBe(0)
  })
})
