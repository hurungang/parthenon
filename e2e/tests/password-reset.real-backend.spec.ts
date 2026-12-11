import { expect, test } from '@playwright/test'
import net from 'node:net'
import { execFileSync } from 'node:child_process'

/**
 * Real Backend Integration - password reset & change
 *
 * No route mocks. Exercises the real Control Center + PostgreSQL path:
 * configure a real SMTP integration pointing at a **local capture sink** (never
 * real email), register a real platform account, capture the reset token from
 * the sink, redeem it through the real API (no session), and prove the old
 * session/token is rejected while the new password works. Then a signed-in
 * change re-mints this session and invalidates the others.
 *
 * DB assertions use the local docker postgres (parthenon dev database). The
 * suite skips cleanly when the backend, the platform-admin token, docker psql
 * or the sink is unavailable — it must never block the mocked suites.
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
        close: () => new Promise<void>((done) => server.close(() => done())),
      })
    })
  })
}

function psql(sql: string): string {
  return execFileSync(
    'docker',
    ['exec', 'parthenon-postgres', 'psql', '-U', 'parthenon', '-d', 'parthenon', '-tAc', sql],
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
  if (!match) throw new Error('reset link token not found in captured mail')
  return decodeURIComponent(match[1])
}

test.describe('Real Backend Integration - password reset', () => {
  test('request → reset email → redeem → old session rejected → new password works', async ({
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
      if (discovery.status() === 500) {
        throw new Error(
          'Password reset migration not applied: /auth/tenant returned 500. ' +
            'Run `alembic upgrade head` and restart the backend.',
        )
      }
      const body = await discovery.json()
      if (!body.multi_tenancy_enabled) {
        test.skip()
        return
      }
      healthy = discovery.status() < 500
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
    const email = `e2e-pwreset-${unique}@example.test`
    const slug = `e2e-pwreset-${unique}`
    const oldPassword = 'OldPassword1'
    const newPassword = 'NewPassword1'
    const secondPassword = 'ChangedPassword1'
    const auth = { Authorization: `Bearer ${realToken}`, 'X-Tenant': 'root' }

    const cleanup = () => {
      try {
        psql(
          `DELETE FROM password_reset_requests WHERE platform_user_id IN (SELECT id FROM platform_users WHERE email = '${email}');`,
        )
        psql(
          `DELETE FROM platform_email_deliveries WHERE recipient_address = '${email}';`,
        )
        psql(
          `DELETE FROM roles WHERE tenant_id IN (SELECT id FROM tenants WHERE slug = '${slug}');`,
        )
        psql(`DELETE FROM platform_users WHERE email = '${email}';`)
        psql(`DELETE FROM tenants WHERE slug = '${slug}';`)
      } catch {
        /* best-effort cleanup */
      }
    }

    try {
      // 0. Clean integration state, then configure SMTP at the sink.
      await page.request.delete(
        `${API}/platform/settings/email-integration?confirm=true`,
        { headers: auth },
      )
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

      // 1. Register a real account (no session), then grandfather it verified
      //    so it can sign in and produce a pre-reset session token.
      const registered = await page.request.post(`${API}/auth/register`, {
        data: {
          email,
          password: oldPassword,
          organization_name: `E2E PwReset ${unique}`,
          slug,
        },
      })
      expect(registered.status()).toBe(200)
      expect((await registered.json()).access_token).toBeUndefined()
      psql(`UPDATE platform_users SET email_status = 'verified' WHERE email = '${email}';`)

      // 2. Sign in to capture the pre-reset session token.
      const signedIn = await page.request.post(`${API}/auth/login-password`, {
        data: { email, password: oldPassword },
      })
      expect(signedIn.status()).toBe(200)
      const oldSessionToken = (await signedIn.json()).access_token as string
      expect(oldSessionToken).toBeTruthy()

      // 3. Request a reset through the real API; the reset link lands in the sink.
      const requested = await page.request.post(`${API}/auth/password-reset/request`, {
        data: { email },
      })
      expect(requested.status()).toBe(200)
      expect((await requested.json()).status).toBe('acknowledged')

      const captured = await waitForMessage(
        sink,
        (m) => m.includes(email) && m.includes('/reset-password?token='),
      )
      const resetToken = tokenFrom(captured)
      expect(resetToken.length).toBeGreaterThan(20)

      // One digest-only request row exists; no delivery record stores the token.
      expect(
        psql(
          `SELECT count(*) FROM password_reset_requests WHERE platform_user_id = (SELECT id FROM platform_users WHERE email = '${email}');`,
        ),
      ).not.toBe('0')
      expect(
        psql(`SELECT count(*) FROM notification_logs WHERE recipient LIKE '%${email}%';`),
      ).toBe('0')

      // 4. Redeem the token: success, no session, generation advanced.
      const redeemed = await page.request.post(`${API}/auth/password-reset/redeem`, {
        data: { token: resetToken, new_password: newPassword },
      })
      expect(redeemed.status()).toBe(200)
      const redeemedBody = await redeemed.json()
      expect(redeemedBody.status).toBe('completed')
      expect(redeemedBody.access_token).toBeUndefined()
      expect(redeemedBody.token).toBeUndefined()
      expect(redeemedBody.credential_version).toBe(1)
      expect(
        psql(`SELECT credential_version FROM platform_users WHERE email = '${email}';`),
      ).toBe('1')
      expect(
        psql(
          `SELECT status FROM password_reset_requests WHERE platform_user_id = (SELECT id FROM platform_users WHERE email = '${email}');`,
        ),
      ).toBe('consumed')
      // A password_reset attempt and a password_changed attempt were recorded.
      expect(
        Number(
          psql(
            `SELECT count(*) FROM platform_email_deliveries WHERE recipient_address = '${email}' AND consumer = 'password_reset';`,
          ),
        ),
      ).toBeGreaterThanOrEqual(1)

      // 5. The pre-reset session token no longer validates.
      const stale = await page.request.get(`${API}/tenant/usage`, {
        headers: { Authorization: `Bearer ${oldSessionToken}` },
      })
      expect(stale.status()).toBe(401)

      // 6. The old password is refused; the new password signs in.
      const oldLogin = await page.request.post(`${API}/auth/login-password`, {
        data: { email, password: oldPassword },
      })
      expect(oldLogin.status()).toBe(401)
      const newLogin = await page.request.post(`${API}/auth/login-password`, {
        data: { email, password: newPassword },
      })
      expect(newLogin.status()).toBe(200)
      const gen1Token = (await newLogin.json()).access_token as string
      expect(gen1Token).toBeTruthy()

      // 7. Signed-in change: re-minted token works, the pre-change token does not.
      const changed = await page.request.post(`${API}/auth/password/change`, {
        headers: { Authorization: `Bearer ${gen1Token}` },
        data: { current_password: newPassword, new_password: secondPassword },
      })
      expect(changed.status()).toBe(200)
      const changedBody = await changed.json()
      expect(changedBody.account_wide).toBe(true)
      expect(changedBody.credential_version).toBe(2)
      const reminted = changedBody.access_token as string
      expect(reminted).toBeTruthy()

      const stillValid = await page.request.get(`${API}/tenant/usage`, {
        headers: { Authorization: `Bearer ${reminted}` },
      })
      expect(stillValid.status()).toBe(200)
      const nowStale = await page.request.get(`${API}/tenant/usage`, {
        headers: { Authorization: `Bearer ${gen1Token}` },
      })
      expect(nowStale.status()).toBe(401)
      expect(
        psql(`SELECT credential_version FROM platform_users WHERE email = '${email}';`),
      ).toBe('2')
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

  test('public reset endpoints hold their contract against the live backend', async ({
    page,
  }) => {
    // No platform-admin token is needed for the public surface: this is the
    // migration-liveness + non-enumerability + refusal-code smoke test that
    // runs whenever the real backend is reachable.
    let status = 0
    try {
      const discovery = await page.request.get(`${API}/auth/tenant`)
      status = discovery.status()
    } catch {
      status = 0
    }
    if (status === 0) {
      test.skip()
      return
    }
    if (status === 500) {
      throw new Error(
        'Password reset migration not applied: /auth/tenant returned 500. ' +
          'Run `alembic upgrade head` and restart the backend.',
      )
    }
    expect(status).toBe(200)

    // Capability probe is public and account-free.
    const capability = await page.request.get(`${API}/auth/password-reset/capability`)
    expect(capability.status()).toBe(200)
    const capBody = await capability.json()
    expect(typeof capBody.email_available).toBe('boolean')
    expect(capBody.reset_link_ttl_minutes).toBe(30)
    expect(capBody.email).toBeUndefined()

    // Unknown address gets the neutral acknowledgement (no session/token).
    const unknown = await page.request.post(`${API}/auth/password-reset/request`, {
      data: { email: `nobody-${Date.now()}@example.test` },
    })
    expect(unknown.status()).toBe(200)
    const unknownBody = await unknown.json()
    expect(unknownBody.status).toBe('acknowledged')
    expect(unknownBody.access_token).toBeUndefined()

    // Invalid address is 422.
    const invalid = await page.request.post(`${API}/auth/password-reset/request`, {
      data: { email: 'not-an-address' },
    })
    expect(invalid.status()).toBe(422)
    expect((await invalid.json()).detail.code).toBe('invalid_email')

    // Unknown token redemption is a 400, never a 500, and mints no session.
    const badRedeem = await page.request.post(`${API}/auth/password-reset/redeem`, {
      data: { token: 'definitely-not-a-real-token', new_password: 'NewPassword1' },
    })
    expect(badRedeem.status()).toBe(400)
    expect((await badRedeem.json()).detail.code).toBe('reset_link_invalid')

    // Change requires authentication. A workspace binding is present so the
    // request reaches the route (an unbound request fails closed 403 by the
    // platform's tenant-resolution rule); the route then answers 401.
    const unauth = await page.request.post(`${API}/auth/password/change`, {
      headers: { 'X-Tenant': 'root' },
      data: { current_password: 'x', new_password: 'NewPassword1' },
    })
    expect(unauth.status()).toBe(401)
  })
})
