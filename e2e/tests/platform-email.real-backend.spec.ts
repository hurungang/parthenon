import { expect, test } from '@playwright/test'
import net from 'node:net'
import { execFileSync } from 'node:child_process'

/**
 * Real Backend Integration - platform email
 *
 * No route mocks. Exercises the real Control Center + PostgreSQL path:
 * save a real SMTP integration pointing at a **local capture sink** (no real
 * mail), run a real test send, register a real account (no session), get the
 * distinct `email_not_verified` refusal, capture the verification token from
 * the sink, confirm it (no session), and sign in successfully.
 *
 * DB assertions use the local docker postgres (parthenon dev database).  The
 * suite skips cleanly when the backend, token, docker psql or the local sink is
 * unavailable — it must never block the mocked suites.
 */

const API = 'http://localhost:8000/api/v1'

interface SmtpSink {
  port: number
  messages: string[]
  close: () => Promise<void>
}

function startSmtpSink(): Promise<SmtpSink> {
  return new Promise((resolve, reject) => {
    const messages: string[] = []
    const server = net.createServer((socket) => {
      let buffer = ''
      let inData = false
      let data = ''
      let authStage: 'none' | 'username' | 'password' = 'none'
      socket.write('220 localhost ESMTP Parthenon E2E sink\r\n')

      socket.on('data', (chunk) => {
        buffer += chunk.toString('utf8')

        if (inData) {
          const end = buffer.indexOf('\r\n.\r\n')
          if (end === -1) return
          data += buffer.slice(0, end)
          buffer = buffer.slice(end + 5)
          messages.push(data)
          data = ''
          inData = false
          socket.write('250 2.0.0 OK queued\r\n')
        }

        let lines = buffer.split('\r\n')
        buffer = lines.pop() ?? ''
        for (const raw of lines) {
          const line = raw.trimEnd()
          if (authStage === 'username') {
            authStage = 'password'
            socket.write('334 UGFzc3dvcmQ6\r\n')
            continue
          }
          if (authStage === 'password') {
            authStage = 'none'
            socket.write('235 2.7.0 Authentication successful\r\n')
            continue
          }
          const upper = line.toUpperCase()
          if (upper.startsWith('EHLO') || upper.startsWith('HELO')) {
            socket.write('250-localhost\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n')
          } else if (upper.startsWith('AUTH LOGIN')) {
            authStage = 'username'
            socket.write('334 VXNlcm5hbWU6\r\n')
          } else if (upper.startsWith('AUTH PLAIN')) {
            socket.write('235 2.7.0 Authentication successful\r\n')
          } else if (upper.startsWith('MAIL FROM')) {
            socket.write('250 2.1.0 OK\r\n')
          } else if (upper.startsWith('RCPT TO')) {
            socket.write('250 2.1.5 OK\r\n')
          } else if (upper.startsWith('DATA')) {
            inData = true
            socket.write('354 End data with <CR><LF>.<CR><LF>\r\n')
          } else if (upper.startsWith('QUIT')) {
            socket.write('221 2.0.0 Bye\r\n')
            socket.end()
          } else if (upper.startsWith('RSET') || upper.startsWith('NOOP')) {
            socket.write('250 2.0.0 OK\r\n')
          } else {
            socket.write('250 2.0.0 OK\r\n')
          }
        }
      })
    })
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      if (!address || typeof address === 'string') {
        reject(new Error('sink did not bind'))
        return
      }
      resolve({
        port: address.port,
        messages,
        close: () =>
          new Promise<void>((done) => {
            server.close(() => done())
          }),
      })
    })
  })
}

function psql(sql: string): string {
  return execFileSync(
    'docker',
    [
      'exec',
      'parthenon-postgres',
      'psql',
      '-U',
      'parthenon',
      '-d',
      'parthenon',
      '-tAc',
      sql,
    ],
    { encoding: 'utf8' },
  ).trim()
}

async function waitForMessage(
  sink: SmtpSink,
  predicate: (message: string) => boolean,
  timeoutMs = 15_000,
): Promise<string> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const found = sink.messages.find(predicate)
    if (found) return found
    await new Promise((r) => setTimeout(r, 200))
  }
  throw new Error('capture mailbox did not receive the expected message')
}

function tokenFrom(message: string): string {
  const decoded = message.replace(/=\r?\n/g, '')
  const match = decoded.match(/token=([^\s"'&>]+)/)
  if (!match) throw new Error('verification link token not found in captured mail')
  return decodeURIComponent(match[1])
}

test.describe('Real Backend Integration - platform email', () => {
  test('configure → test send → register → blocked sign-in → verify → sign in', async ({
    page,
  }) => {
    const realToken = process.env.E2E_REAL_BACKEND_TOKEN
    if (!realToken) {
      test.skip()
      return
    }

    let healthy = false
    try {
      const discovery = await page.request.get(`${API}/auth/tenant`)
      healthy = discovery.status() < 500
      if (discovery.status() === 500) {
        throw new Error(
          'Platform email migration not applied: /auth/tenant returned 500. ' +
            'Run `alembic upgrade head` and restart the backend.',
        )
      }
      const body = await discovery.json()
      if (!body.multi_tenancy_enabled) {
        test.skip()
        return
      }
    } catch (err) {
      if (err instanceof Error && err.message.includes('migration not applied')) {
        throw err
      }
      healthy = false
    }
    if (!healthy) {
      test.skip()
      return
    }

    try {
      psql('select 1')
    } catch {
      test.skip()
      return
    }

    const sink = await startSmtpSink()
    const unique = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`
    const email = `e2e-platform-email-${unique}@example.test`
    const slug = `e2e-pe-${unique}`
    const password = 'E2ePassword1'
    const auth = { Authorization: `Bearer ${realToken}`, 'X-Tenant': 'root' }

    const cleanup = () => {
      try {
        // Remove the tenant's roles first: deleting the tenant would SET NULL
        // on their tenant_id and collide with the global role-name constraint.
        psql(
          `DELETE FROM roles WHERE tenant_id IN (SELECT id FROM tenants WHERE slug = '${slug}');`,
        )
        psql(`DELETE FROM platform_users WHERE email = '${email}';`)
        psql(`DELETE FROM tenants WHERE slug = '${slug}';`)
        psql(
          "DELETE FROM platform_email_deliveries WHERE recipient_address LIKE 'e2e-platform-email-%';",
        )
      } catch {
        /* best-effort cleanup */
      }
    }

    try {
      // 0. Start from a clean integration state.
      await page.request.delete(
        `${API}/platform/settings/email-integration?confirm=true`,
        { headers: auth },
      )

      // 1. Save a real SMTP integration pointing at the sink.
      const saved = await page.request.put(
        `${API}/platform/settings/email-integration`,
        {
          headers: auth,
          data: {
            enabled: true,
            provider_family: 'smtp',
            sender_address: 'platform-e2e@example.test',
            sender_name: 'Platform E2E',
            settings: {
              smtp_host: '127.0.0.1',
              smtp_port: String(sink.port),
              smtp_username: 'sink-user',
              use_tls: 'false',
            },
            credential: 'sink-password',
          },
        },
      )
      expect(saved.status()).toBe(200)
      expect((await saved.json()).configured).toBe(true)
      expect(JSON.stringify(await saved.json())).not.toContain('sink-password')

      // 2. Real test send through the sink.
      const testSend = await page.request.post(
        `${API}/platform/settings/email-integration/test-send`,
        { headers: auth, data: { recipient: 'operator@example.test' } },
      )
      expect(testSend.status()).toBe(200)
      const testBody = await testSend.json()
      expect(testBody.status).toBe('sent')
      expect(testBody.availability.status).toBe('working')
      await waitForMessage(sink, (message) => message.includes('operator@example.test'))

      // 3. Real registration: account/tenant/membership created, no session.
      const registered = await page.request.post(`${API}/auth/register`, {
        data: {
          email,
          password,
          organization_name: `E2E Platform Email ${unique}`,
          slug,
        },
      })
      expect(registered.status()).toBe(200)
      const reg = await registered.json()
      expect(reg.email_status).toBe('unverified')
      expect(reg.verification_required).toBe(true)
      expect(reg.next_step).toBe('check_email')
      expect(reg.access_token).toBeUndefined()
      expect(reg.token_type).toBeUndefined()
      expect(['sent', 'unconfirmed', 'unavailable']).toContain(reg.verification.outcome)

      const captured = await waitForMessage(sink, (message) =>
        message.includes(email),
      )
      const token = tokenFrom(captured)

      // 4. Correct password is refused with the distinct gate outcome.
      const blocked = await page.request.post(`${API}/auth/login-password`, {
        data: { email, password },
      })
      expect(blocked.status()).toBe(403)
      const blockedBody = await blocked.json()
      expect(blockedBody.detail.code).toBe('email_not_verified')
      expect(blockedBody.access_token).toBeUndefined()

      // Real DB: unverified before confirmation, one attempt per send.
      expect(
        psql(`SELECT email_status FROM platform_users WHERE email = '${email}';`),
      ).toBe('unverified')
      const deliveriesBefore = Number(
        psql(
          `SELECT count(*) FROM platform_email_deliveries WHERE recipient_address = '${email}';`,
        ),
      )
      expect(deliveriesBefore).toBeGreaterThanOrEqual(1)
      expect(
        psql(
          `SELECT count(*) FROM notification_logs WHERE recipient LIKE '%${email}%';`,
        ),
      ).toBe('0')

      // 5. Confirm from the result page (no session), then sign in.
      await page.goto(`/verify-email?token=${encodeURIComponent(token)}`)
      await expect(page.getByText('Your email address is verified')).toBeVisible()
      expect(await page.evaluate(() => localStorage.getItem('access_token'))).toBeNull()

      expect(
        psql(`SELECT email_status FROM platform_users WHERE email = '${email}';`),
      ).toBe('verified')
      expect(
        psql(
          `SELECT status FROM email_verification_requests WHERE platform_user_id = (SELECT id FROM platform_users WHERE email = '${email}');`,
        ),
      ).toBe('used')

      const signedIn = await page.request.post(`${API}/auth/login-password`, {
        data: { email, password },
      })
      expect(signedIn.status()).toBe(200)
      const signedInBody = await signedIn.json()
      expect(signedInBody.access_token).toBeTruthy()
      expect(signedInBody.tenant_slug).toBe(slug)

      // 6. Removing the integration leaves historical deliveries with a null
      //    integration reference but readable (evidence outlives config).
      const removed = await page.request.delete(
        `${API}/platform/settings/email-integration?confirm=true`,
        { headers: auth },
      )
      expect(removed.status()).toBe(200)
      expect((await removed.json()).configured).toBe(false)
      expect(
        psql(
          `SELECT count(*) FROM platform_email_deliveries WHERE recipient_address = '${email}' AND integration_id IS NULL;`,
        ),
      ).toBe(String(deliveriesBefore))
    } finally {
      await sink.close()
      try {
        await page.request.delete(
          `${API}/platform/settings/email-integration?confirm=true`,
          { headers: auth },
        )
      } catch {
        /* ignore */
      }
      cleanup()
    }
  })
})
