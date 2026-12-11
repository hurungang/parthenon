# Operations Notes: Platform Email Integration

What an operator and support team must watch and do once the platform has its own email sender. Everything here happens inside **Control Center**; Agent Runtime and Communication Hub gain no events, endpoints or dashboards. Email is **operator-owned, but it is no longer optional for self-serve onboarding**: self-serve registration is offered only while the integration can send, and a new platform-issued account cannot sign in until its address is verified. The failure mode to design for is therefore **"platform mail is dead, so registration has closed and newly registered users are stuck at the sign-in gate"** — while existing verified accounts and OIDC-federated sign-in keep working, so the outage can still go unnoticed.

**Operator precondition:** configure the integration and complete a successful test **before relying on self-serve registration**. If the integration is removed, disabled or failing, registration closes automatically and any account registered but not yet verified cannot sign in.

Series marked *proposed* have no dedicated OTel counter yet and must be derived from the delivery record and the log events in [Logging](#2-logging) until instrumentation ships. No new metrics backend is introduced: use the existing OTEL pipeline, structured logs and the platform delivery record.

---

## 1. Monitoring

### Signals

| Signal | Proposed series | Why it matters |
|---|---|---|
| Integration derived state | `platform_email.integration_state{state}` — gauge, one-hot over `not_configured`, `configured_unverified`, `working`, `failing` | **The single most important signal.** `not_configured` covers no integration or a disabled one; either way all platform mail is off, **self-serve registration is closed**, and unverified users cannot sign in, while the rest of the product still looks healthy. Never store this as a mutable field — derive it from the integration plus recorded attempts. |
| Last successful send | `platform_email.last_success_age_seconds` (age of `last_success_at`) | Proves mail is actually leaving. A growing age while enabled and attempts exist is the earliest honest sign of regression. |
| Last failure and reason | `platform_email.last_failure_age_seconds` plus `last_failure_reason` in logs/record | Distinguishes a live failure from a stale one. Keep the reason out of metric labels (cardinality); read it from the delivery record or log. |
| Delivery attempts by consumer and outcome | `platform_email.attempt_total{consumer,outcome}` — consumer `registration_verification` / `password_reset` / `password_changed` / `test_send`; outcome `delivered` / `failed` / `unavailable` | Volume and outcome split per consumer. `unavailable` means not configured, disabled, undecryptable credential or an unknown provider family — not a provider rejection. |
| Attempt latency | `platform_email.attempt_duration_seconds{consumer}` (optional) | Provider slowness; useful when users report "nothing arrived" while sends eventually succeed. |
| Verification token lifecycle | `platform_email.verification_total{event,reason}` — event `issued`, `consumed`, `refused`, `throttled`; refusal reason `expired`, `used`, `superseded`, `unknown`, `already_verified` | Shows whether verification converts. A `refused` spike split by reason tells stale links from bad links from mail-scanner prefetch. |
| Resend throttle hits | `platform_email.resend_throttle_total` (or the `throttled` event above) | Request bursts, aggressive resend UIs, or a user retrying because mail never arrived. Resend volume is also a proxy for unverified users trying to reach the sign-in gate. |
| Registration availability | `platform_email.registration_available` — gauge `1`/`0`, derived from the same four-state indicator | **The new admission fact.** `0` whenever the integration is not configured, disabled or known-failing; registration is then refused for every visitor and no account is written. A drop to `0` is a self-serve outage even though sign-in still looks healthy. |
| Unverified sign-in refusals | `platform_email.sign_in_refused_total{reason="email_not_verified"}` | Volume of users who proved their password but cannot enter because their address is unverified. Expected at a low level in steady state; a spike right after rollout or after registration reopens is normal, a sustained high level means verification is not completing. |
| Verification completion rate | `consumed / issued` from `platform_email.verification_total` (24h rolling) | The gate's real health: if `issued` climbs while `consumed` does not, users are being registered into a lockout. Pair with the refusal-reason split to see whether mail is late, links are stale, or mail never arrived. |
| Successful platform sign-ins | `auth.sign_in_total{result="success"}` for platform-issued accounts (existing series) | Compare before/after rollout. A step drop immediately after deploy means the gate or a missed backfill is blocking legitimate users — the single clearest signal of a bad rollout. |
| Test-send outcomes | `platform_email.test_send_total{outcome}` | Operator-initiated confidence checks. A failed test is the clearest proof the configuration is still broken. |
| Credential decrypt failures | `platform_email.decrypt_failure_total` (optional) | Key rotation, vault misconfiguration or a missing secret-registry entry. Never label by credential or record id. |

### Derived-state precedence (for correct alert interpretation)

No integration row, or a disabled integration → **not configured** (short-circuits before send history). Enabled with no terminal attempt yet, or only a pending one → **configured but not verified**. Latest terminal attempt delivered → **working**. Latest terminal attempt failed → **failing**. At equal terminal timestamps the failure wins. Attempts made while unconfigured carry a null integration reference and cannot taint a new integration. **Registration is open only for `configured_unverified` and `working`; `not_configured` and `failing` close it.**

### Privacy constraint

- **No per-address, per-account or per-request metric labels.** No `email`, `account_id`, `request_id`, recipient or free-form label on any platform email series; every series is aggregate.
- The recipient address exists only in the platform delivery record, which is access-controlled. It must not be copied into metrics, dashboards or shared status pages.
- Whether an address has an account may be distinguishable **inside** audit/delivery records for operators, but must never cross into any user-visible surface. The reset confirmation is identical for matching and non-matching addresses by design.
- Do not build a "which addresses failed" dashboard. Support investigations query the delivery record deliberately, by an operator, against a specific request.

### Alerts

| Alert | Condition | Severity | First action |
|---|---|---|---|
| `PlatformEmailIntegrationFailing` | Derived state is `failing` for 5 minutes | Critical | Read the last failure reason and the newest failed delivery row; check provider status, credential and egress. **Registration is closed while failing and unverified users cannot sign in**; existing verified and federated sign-in still work. Fix, then send a test. |
| `PlatformEmailNoSuccessfulSend24h` | Integration enabled, at least one attempt recorded in 24h, zero delivered in 24h | Critical | All platform mail is dead while demand exists, so registration is refused and verification cannot complete. Check egress, provider account standing, credential decryption and the delivery record's failure reasons. A quiet deployment with no attempts must not fire this alert. |
| `PlatformEmailRegistrationClosed` | `registration_available = 0` for 5 minutes with registration traffic, or any transition to `0` while an integration was previously working | Critical | Self-serve registration is refused for every visitor. Confirm the integration is configured and enabled, read the failure reason if failing, and send a test. Do not "fix" it by bypassing the gate — there is no supported way to register without a sendable integration. |
| `PlatformEmailUnverifiedSignInSpike` | `sign_in_refused_total{reason="email_not_verified"}` above 3× baseline (or an absolute floor) for 15 minutes | Warning | Users are proving their password but cannot enter. Check verification completion, delivery outcomes and resend throttling; a short spike right after rollout or after registration reopens is expected. |
| `PlatformEmailVerificationCompletionDrop` | `consumed / issued < 0.50` over 24h with at least 20 issued | Warning | Registrations are not converting into verified accounts. Split by refusal reason and check the delivery record: late mail, scanner prefetch, or sends failing after the account was created. |
| `PlatformEmailSignInSuccessDrop` | Successful platform sign-ins down >20% against the 7-day baseline for 30 minutes | Critical | Suspect the gate or the grandfathering backfill, not an auth outage. Check unverified refusals, confirm existing accounts read verified in the database, and check the migration was applied at rollout. |
| `PlatformEmailDeliveryFailureRate` | `failed / (delivered + failed) > 0.10` for 15 minutes, minimum 10 attempts | Warning | Provider outage, throttling, quota or credential failure. Expect honest "could not send" messages and a closed registration; do not expect silent retries. |
| `PlatformEmailVerificationRefusalSpike` | `refused / all verification confirmations > 0.30` (or 3× baseline) for 15 minutes, minimum 10 confirmations | Warning | Split by reason: `expired` → mail delay or late clicks; `used` / `already_verified` → scanner prefetch or repeated clicks; `superseded` → user requested a newer link; `unknown` → malformed or wrong-origin links. |
| `PlatformEmailCredentialUndecryptable` (recommended) | Any sustained credential decrypt failure | Critical | Treat as a key-custody incident: `CREDENTIAL_VAULT_KEY` changed or vault unavailable. Restore the key or re-enter the credential; check tenant credentials for the same symptom. |
| `PlatformEmailTestSendFailed` (informational) | `test_send_total{outcome="failed"} > 0` | Info | The operator just proved the configuration is broken; use the returned provider reason. Not a page. |

Alert `PlatformEmailNoSuccessfulSend24h` must require at least one attempt, otherwise a deployment that legitimately sends no mail would page forever. `PlatformEmailRegistrationClosed` should not page while registration traffic is zero (a deployment with registration never used), but it must fire when the gate closes after having been open.

### Dashboard

Add a **Platform Email** panel to the platform settings / auth-pipeline dashboard: the four-state indicator as a red/green stat, **registration open/closed**, attempts by consumer and outcome, delivery failure ratio, last-success age, the verification issue → consume funnel with refusal reasons and the **completion rate**, throttle rate, **unverified sign-in refusals**, **successful platform sign-ins against the pre-rollout baseline**, and recent test-send outcomes. Aggregate only; drill into the delivery record for a named support case.

---

## 2. Logging

All platform email events are written by Control Center to `backend/logs/control-center.log` (container stdout; Loki selector `{service="control-center"}`).

### What is logged

| Event | Level | Fields |
|---|---|---|
| `platform_email.integration.saved` | INFO | `actor`, `provider_family`, `sender_address`, changed key **names** only, derived state before/after |
| `platform_email.integration.disabled` | INFO | `actor`, derived state after |
| `platform_email.integration.removed` | INFO | `actor`, removal confirmation |
| `platform_email.integration.tested` | INFO/WARN | `actor`, `delivery_id`, outcome, provider reason, duration |
| `platform_email.dispatch.completed` | INFO/WARN | `delivery_id`, `integration_id`, `consumer`, `provider_family`, outcome, reason code, duration |
| `platform_email.verification.issued` | INFO | `request_id`, `source`, `delivery_id`, outcome |
| `platform_email.verification.consumed` | INFO | `request_id`, `account_id` (UUID only), outcome |
| `platform_email.verification.refused` | WARN | refusal reason, `request_id` when resolvable |
| `platform_email.verification.throttled` | WARN | `scope`, `retry_after_s` |
| `platform_email.registration.refused` | INFO | the derived availability reason (`not_configured`, `disabled`, `failing`) and that nothing was written; never an address or account id |
| `platform_email.sign_in.refused` | INFO | outcome `email_not_verified`, `account_id` (UUID only); never the password or any credential material |
| `platform_email.credential.decrypt_failed` | ERROR/WARN | location key only, never a value, fragment or length |

The root-tenant audit events (`platform_email_integration_created/updated/tested/disabled/removed`, `platform_email_verification_requested/completed`) are the record of record for operator actions and verification transitions; ordinary sends are answered from the delivery record, not the audit trail.

**`email_not_verified` is a distinct outcome, not a credential failure.** It is logged separately from an invalid-credential refusal (which stays generic and carries no verification detail), and neither line ever logs a password, password hash, token or provided credential. Registration refusals are logged with the availability reason that closed the gate, so "why can nobody sign up?" is answerable from the log without inspecting individual visitors.

### Redaction — hard rule, no exceptions

- **Never log**: the credential value, any fragment or length; the message body or rendered link; the raw verification token; the token digest; the full recipient address in general log lines.
- The **recipient address lives only in the platform delivery record** (access-controlled), which exists so support can answer "did it send, to whom, and why not?" Do not duplicate it into ordinary logs, traces, metric labels or dashboards.
- The verification link carries the token in a URL. Edge / reverse-proxy access logs and frontend analytics must not record the confirmation page URL with its query string; strip or mask it. The token is submitted to Control Center in a request body, and request bodies are not logged for these routes.
- Provider errors are stored as status/message only. If a provider echoes the submitted body, the echo is dropped before persistence and before logging.
- Platform-scope property values are encrypted at rest and surfaced only as a *configured* indicator. No response, log, audit payload or delivery row contains a credential.

### Correlating a support request

1. Capture from the user: the address, approximate time, and the consumer (verification, password reset, password-changed notice, or an operator test).
2. Query the **platform delivery record** filtered by recipient and date (optionally consumer/status). Read consumer, sender, status, created/delivered timestamps, failure reason, integration reference and correlation id.
3. Take the `delivery_id` into `control-center.log` to see the dispatch line and reason code. Take the correlation id to the verification or reset request row and its audit event.
4. Configuration and test history come from the audit events and the `platform_email.integration.*` lines — never from the credential.
5. The delivery record is authoritative for "did it send?". Logs are supplementary. For a reset request, absence of a delivery row is **not** proof that no account exists: the request may have been suppressed or throttled before dispatch. A row with outcome `unavailable` and a null integration reference means no integration was configured or it was disabled — it does not tell you whether an account exists either. Never use record presence, absence or content to confirm account existence to the requester.

Agent Runtime and Communication Hub show **no** platform email events by design. A platform-account sign-in appears there only as an ordinary authentication decision; do not add platform-email correlation to those services.

---

## 3. Common Issues

### 1. Not configured

**Symptom** — Platform settings shows *not configured*; the registration form is unavailable with one honest message for every visitor; the reset entry point shows the unavailable message for every visitor.

**Diagnosis** — No integration row exists, or the operator disabled it. A disabled integration keeps its configuration and credential but sends nothing, derives as not configured, and **therefore closes self-serve registration**. Anyone already registered but unverified cannot sign in until email is restored.

**Fix** — Configure or re-enable the integration in platform settings, then send a test. Registration reopens once the test succeeds (or at least once the integration is configured, enabled and not known-failing). Never improvise a tenant channel.

### 2. Configured but not yet verified

**Symptom** — State is *configured but not yet verified*; the credential shows configured; no successful send is recorded.

**Diagnosis** — The integration was saved but no attempt has succeeded, including a test. This is **not working**; configured is never presented as working.

**Fix** — Send a test to a controlled address and act on the true outcome. Only a successful attempt earns *working*.

### 3. Failing SMTP authentication, TLS or port

**Symptom** — State *failing*; delivery records failed with an SMTP auth, TLS handshake, connection-refused or timeout reason.

**Diagnosis** — Wrong host/port, username/password mismatch, TLS mode mismatch (STARTTLS vs implicit TLS), relay rejects the sender, or the relay is unreachable. While the state is failing, **self-serve registration is refused for every visitor** and unverified users stay blocked at sign-in.

**Fix** — Correct the non-secret settings, re-enter the credential if it changed (a blank field preserves the stored one; a replacement is never echoed), and test again. Confirm the sender address is permitted by the relay.

### 4. SendGrid or Resend API key invalid

**Symptom** — Delivery records failed with 401/403; state *failing*.

**Diagnosis** — Key revoked, wrong scope, wrong environment, or the sender address/domain is not verified at the provider.

**Fix** — Issue a new key with send permission, verify the sender/domain at the provider, re-enter the key in platform settings, and test. Do not paste the key into a ticket or chat.

### 5. Provider rate limits or quotas

**Symptom** — Intermittent failures under a burst (for example a wave of registrations); provider returns 429 or a quota/limit reason.

**Diagnosis** — Plan quota exhausted, per-second or per-day provider limit, or sender reputation throttling. Sends are single-attempt and never retried silently.

**Fix** — Restore quota or raise the provider plan; reduce burst pressure if it is self-inflicted. Failures are honest and users see "could not be sent"; they are not a false success.

### 6. Outbound network blocked

**Symptom** — Connection timeouts or DNS failures from Control Center while the provider is healthy elsewhere.

**Diagnosis** — Egress firewall or network policy blocks SMTP 587/465 or HTTPS 443 from the Control Center workload.

**Fix** — Allow egress from the Control Center container/pod and verify with a test send. No egress change is needed for Agent Runtime or Communication Hub.

### 7. Verification email not received

**Symptom** — User says no verification mail arrived.

**Diagnosis, in order** — (a) Is the integration configured and not disabled? (b) Is there a delivery record? `delivered` means the provider accepted it: check spam/quarantine, corporate filtering, sender reputation, and address typos or normalisation. `failed` means a provider problem — see issues 3–6. `unavailable` with a null integration reference means no integration was configured or it was disabled. No record at all means the request was throttled or suppressed before dispatch. (c) Was the account already verified or the link superseded? (d) Does the link point at the wrong host? A wrong `FRONTEND_BASE_URL` on Control Center produces a link the user cannot follow even though the token is valid; fix the variable and have the user resend.

**Fix** — Repair the integration if needed, then have the user resend (throttled). Until they verify, they **cannot sign in** — this is expected, not a separate failure. Address *changes* are out of scope for this change, so a mistyped address cannot be corrected in-product; do not promise it can.

### 8. Verification link expired, used or superseded

**Symptom** — The confirmation page refuses with expired, already used or unknown; or reports already verified.

**Diagnosis** — Verification links live 24 hours, are single use, and a newer resend supersedes every older pending link. A mail-security scanner that prefetches links can consume one without the user acting.

**Fix** — Request a new link. Until a fresh link is used the account stays unverified and **cannot sign in**; that refusal is the gate working, not a second fault. This change exposes no manual "mark verified" path; do not edit rows to force a verification. If links are repeatedly consumed before the user clicks, investigate mail scanning or link previewing.

### 9. Reset link not received

**Symptom** — A platform user requests a reset and no mail arrives.

**Diagnosis** — Check the derived availability first: not configured or failing means no reset mail for anyone. Then check the delivery record for that request. The request confirmation is identical whether or not the address has an account. A missing row means the request was suppressed or throttled before dispatch; a row with outcome `unavailable` and a null integration reference means no integration was configured or it was disabled. Neither tells you whether an account exists.

**Fix** — Repair the integration and have the user retry. **Never tell a requester whether the address has an account**, and never send a reset link from an operator mailbox. The token lifetime, single-use rule, throttling and session invalidation remain owned by `platform-user-password-reset`; see its operations notes for redemption issues.

### 10. Legacy accounts show verified

**Symptom** — Accounts that existed before rollout show verified without anyone clicking a link.

**Diagnosis** — Expected. The migration grandfathers every pre-existing account as verified so nobody is retroactively prompted — or locked out — by an address supplied before the gate existed. Only self-serve registrations after rollout start unverified.

**Fix** — None. Do not "unverify" grandfathered accounts. Federated accounts resolve as provider-owned and receive no platform verification mail. If an account that should be grandfathered reads **unverified** and cannot sign in, see issue 16.

### 11. Route shadowing (integration appears not configured after saving)

**Symptom** — The integration exists and was saved, but the platform settings card or API read returns *not configured* or a setting-by-key 404. The request was swallowed as `/platform/settings/{key}` with `email-integration` treated as a setting key.

**Diagnosis** — Router registration order is wrong: the generic platform settings router is registered before the email-integration router. This is a build defect, not an operator configuration problem.

**Fix** — Ship the build that registers the email-integration router first; a regression test asserts the read resolves the integration view. Do not work around it by renaming the route or writing a setting key.

### 12. Email is down — registration closes and unverified users are blocked

**Symptom** — Platform settings is not configured or failing; the registration form says registration is unavailable; users who registered but had not verified cannot sign in.

**Diagnosis** — Expected by design. Verification is a **hard gate** and the integration is an **admission dependency** for self-serve registration. When mail cannot be sent, registration is refused up front with nothing written, and existing unverified accounts stay blocked at sign-in. Existing verified accounts and OIDC-federated sign-in are unaffected, which is why the platform can look healthy.

**Fix** — Repair the integration and send a test. Registration reopens once the integration is configured, enabled and not known-failing; unverified users can then resend and complete verification. Do not work around it by writing accounts or verification rows by hand.

### 13. Secret misconfiguration after key rotation

**Symptom** — The integration still shows configured, but every send fails with an unavailable/decryption reason after a key change or vault restore.

**Diagnosis** — The platform-scope envelope is encrypted with `CREDENTIAL_VAULT_KEY` through the credential vault. If the key was rotated without re-wrapping, or a wrong key is deployed, the stored credential cannot be decrypted. Configured is derived from row presence, so the surface can still look configured while sends fail.

**Fix** — Restore the correct key, or re-enter the provider credential in platform settings so it is re-encrypted. Re-entering is supported and never echoes the value. Check tenant credentials for the same symptom; they share the vault. Treat an unexplained key change as a security incident. While sends fail, registration is closed and unverified users cannot sign in.

### 14. User registered but cannot sign in — email not verified

**Symptom** — A user who just registered enters the correct password and is refused with an *email not verified* message; no workspace opens.

**Diagnosis** — Expected. Registration creates the account and workspace but issues no session, and the sign-in admission gate refuses an unverified platform-issued account. The refusal is returned only after the password was verified, so it is actionable and distinct from a wrong password — but it still grants no workspace access. Check the delivery record for their verification message: `delivered` means it was accepted by the provider (check spam/filtering), `failed` means a provider problem (issues 3–6), `unavailable` or a missing row means the integration could not send.

**Fix** — Repair the integration if needed, then have the user **resend** the verification message (throttled) and open the newest link. Do not mark the account verified by hand and do not issue a session out of band. If the link was already used, expired or superseded, see issue 8.

### 15. Registration page says registration is unavailable

**Symptom** — Every visitor sees the same "registration cannot proceed because verification email cannot be sent" message; the form is disabled.

**Diagnosis** — The registration availability gate is closed: the integration is not configured, is disabled, or is derived as failing. It is not a frontend bug, and it is identical for every visitor by design (no per-address behaviour).

**Fix** — Read the derived availability in platform settings and the newest delivery failure; fix provider, credential or egress, then send a test. Registration reopens as soon as the integration is configured, enabled and not known-failing. Confirm `platform_email.registration_available` returns to `1`.

### 16. Existing user locked out after upgrade (backfill failure)

**Symptom** — Users who could sign in before the release are refused as *email not verified* immediately after deploy.

**Diagnosis** — The grandfathering backfill did not run or did not cover these accounts; they read `unverified` although they predate the gate. The sign-in gate is correct; the migration outcome is wrong. Confirm the release revision is applied and inspect `email_status` / `email_verified_at` on affected accounts.

**Fix** — Treat as a migration incident: verify the schema is at head and that the backfill executed, then correct the data through the sanctioned migration/repair process — **not** by disabling the gate or writing ad-hoc updates in production. Record affected accounts, and check the `PlatformEmailSignInSuccessDrop` alert. Do not "unverify" anyone to compensate.

### 17. Reset completed but still cannot sign in — verify first

**Symptom** — A user resets their password successfully, then cannot sign in.

**Diagnosis** — Expected if the account is unverified. Password reset never verifies an address and never bypasses the sign-in gate. The reset completion surface should tell the user the address is still unverified and offer a resend.

**Fix** — Have the user complete verification (resend if needed), then sign in with the new password. If they are already verified, treat it as an ordinary sign-in problem, not an email-verification one. Never reveal whether an account exists to someone who has not proved the password.

---

## 4. Master Operations Update Instructions

| File | Add |
|---|---|
| `docs/master/operations/monitoring-metrics.md` | A **Platform Email (Control Center)** block: derived four-state indicator, **registration availability (`1`/`0`)**, last-success/failure age, attempts by consumer/outcome, attempt latency, verification issue/consume/refusal/throttle counts, **verification completion rate**, **unverified sign-in refusals**, **successful platform sign-ins against the pre-rollout baseline**, test-send outcomes, credential decrypt failures. State that all series are aggregate-only, that recipient addresses live only in the delivery record, and that until counters ship they are derived from OTEL plus logs plus the delivery record. No new metrics backend. |
| `docs/master/operations/monitoring-alerts.md` | A **Platform Email Alerts** table including `PlatformEmailIntegrationFailing`, `PlatformEmailNoSuccessfulSend24h`, `PlatformEmailRegistrationClosed`, `PlatformEmailUnverifiedSignInSpike`, `PlatformEmailVerificationCompletionDrop`, `PlatformEmailSignInSuccessDrop`, `PlatformEmailDeliveryFailureRate`, `PlatformEmailVerificationRefusalSpike`, plus the recommended `PlatformEmailCredentialUndecryptable`; include conditions, severities and first actions from §1, each pointing at the runbook and each stating its gate consequence (registration closes; unverified users blocked). |
| `docs/master/operations/logging-platform.md` | A **Platform Email (Control Center)** row/section: the event table from §2, required fields, consumer/outcome vocabulary, and the statement that recipient/link/token/digest/credential never appear in general logs. Call out that **`email_not_verified` is logged distinctly from an invalid-credential refusal**, that neither logs a password, and that **registration refusals log the availability reason**. Include the "Control Center only — Agent Runtime and Communication Hub unchanged" note and search hints. |
| `docs/master/operations/logging-security.md` | Extend the redaction rules with the platform email credential, message body, verification link query string, raw token and digest; note that the recipient address is held only in the access-controlled platform delivery record, and that sign-in/registration refusals never log the password or reveal account existence to an unauthenticated caller. |
| `docs/master/operations/monitoring-dashboards.md` | A **Platform Email** panel group: state stat, **registration open/closed**, attempts by consumer/outcome, failure ratio, last-success age, verification funnel with refusal reasons and **completion rate**, throttle rate, **unverified sign-in refusals**, **successful platform sign-ins vs baseline**, test-send outcomes. Aggregate only. |
| `docs/master/operations/README.md` | Add a Log Sources sentence pointing at the platform email events; add a Runbooks table row for `runbooks/platform-email.md` triggering on "platform mail not arriving; integration says configured but not working; verification/reset email missing; integration failing; **registration unavailable / says it cannot send**; **existing user locked out after upgrade**; **registered but cannot sign in — email not verified**; route shows not configured after save"; add a readiness line: platform email is ready when the derived state is working, **the most recent delivery attempt succeeded, and self-serve registration is open**. (This folder has no `operational-runbooks.md`; the runbook table lives in `README.md` and the file in `runbooks/`.) |
| `docs/master/operations/runbooks/platform-email.md` **(new)** | The operator runbook below, led by the precondition: **configure the integration and complete a successful test before relying on self-serve registration**; while it is absent, disabled or failing, registration is refused up front and unverified users cannot sign in. Include configure, test, read status, disable, remove (both close registration), support lookup, backfill-lockout triage, and what to tell a user who cannot sign in because their email is unverified. |

Do not add platform email events to the Agent Runtime or Communication Hub pages, and do not duplicate the deployment rollout procedure — link to it.

---

## 5. Runbook: Operator — Platform Email Integration

**Who** — a root-tenant member holding a platform role with platform settings manage. Tenant administrators cannot see or change this surface and must not be given access to it.

### Precondition — configure and test before enabling self-serve registration

Self-serve registration is an **admission dependency** of this integration. Do the Configure and Test steps below — including a **successful** test send — before telling anyone registration is open.

- While the integration is **not configured** or **failing**, registration is refused up front for every visitor and no account is written; anyone who registered but had not verified cannot sign in.
- Registration reopens automatically once the integration is configured, enabled and not known-failing. The gate technically opens at that point, but treat a **successful test** as the real go-live: a configured-but-broken integration can still register users it cannot email.
- Existing verified accounts and OIDC-federated sign-in are not affected by a closed integration, so check this surface before concluding "the platform is fine".

### Configure

1. Open Platform Settings and find the Platform Email card (beside the tenancy switch; it is independent of that switch).
2. Choose the provider family: SMTP relay, SendGrid, or Resend — the same families the platform already supports.
3. Enter the sender address and optional sender name. For SMTP add relay host, port, username and TLS mode; for SendGrid/Resend enter the API key.
4. Enter the credential. It is write-only: after saving, the screen shows only *configured*, never the value.
5. Save. The card should now read **configured but not yet verified** with the sender and provider shown.
6. Reopening the dialog pre-populates every non-secret field; the credential field is blank and marked configured. Leaving it blank preserves the stored credential; entering a new value replaces it and is never echoed back.

### Test

1. Use Send Test and enter an address you control.
2. Read the true outcome. Success shows delivered with the time and moves status to **working**; failure shows the provider reason and moves status to **failing**.
3. A test against a not-configured or disabled integration is refused; configure or enable first.
4. Every test is recorded as a delivery attempt with consumer `test_send` and audited with the actor, recipient and outcome — never the credential.

### Read status

| State | Meaning | Registration | Action |
|---|---|---|---|
| **Not configured** | No integration, or it is disabled. Sends nothing. | **Closed** — refused for every visitor | Configure or enable it. |
| **Configured — not yet verified** | Saved, enabled, but no successful send has ever been recorded. | Open, but unproven | Send a test; do not assume it works. |
| **Working** | The most recent recorded attempt succeeded; last-success time is shown. | Open | None; monitor. |
| **Failing** | The most recent recorded attempt failed; failure time and reason are shown. | **Closed** — refused for every visitor | Read the reason, fix the provider/credential/egress, then test. |

Status is derived from real attempts. There is no field to set by hand, so "configured" can never be mistaken for "working". Registration follows this table automatically; there is no separate switch to enable or disable it.

### Disable

- Disabling keeps the configuration and the credential but sends nothing; status reads **not configured**.
- **Self-serve registration closes immediately** and unverified users cannot sign in; existing verified and federated users are unaffected.
- Use it to stop mail deliberately during an incident or rollout, without losing the configuration.
- Re-enabling restores the previous configuration; send a test to re-establish confidence and reopen registration.

### Remove

- Removal requires explicit confirmation and destroys the credential with the integration.
- Afterwards the card shows **not configured**, **self-serve registration is closed**, and a new integration can be configured from scratch.
- Historical delivery records survive with a cleared integration reference, so "we sent it at the time" stays answerable.
- Prefer disable for a temporary outage; remove only when the provider relationship or configuration is being retired.

### Support lookup

1. Query the platform delivery record by recipient and date; note consumer, status, timestamps, failure reason and correlation id.
2. Use the delivery id in `control-center.log` for the dispatch line; use the correlation id for the verification/reset request and audit event.
3. For "registered but cannot sign in", check the account's verification status and the verification delivery record; the sign-in refusal reason (`email_not_verified`) is logged distinctly from invalid credentials.
4. The delivery record is the answer to "did it send, and why not?". Do not ask an operator to read a credential back, and never paste a credential, link or token into a ticket.

### What to tell a user who cannot sign in because their email is unverified

- "Your account and workspace were created, but you need to confirm your email address before you can sign in." Do **not** claim the email was sent if the delivery record says it was not; say the message could not be sent and offer a resend.
- Point them at the **resend** action on the sign-in refusal or the check-email screen; resends are throttled, so tell them to wait if they are asked to try again later.
- If their link is expired or already used, tell them to request a new one; the newest link supersedes older ones.
- For password reset, state that reset email may be unavailable for everyone right now; completing a reset does **not** verify the address, so they must also verify before signing in.
- **Never reveal whether an address has an account.** The reset confirmation is identical for known and unknown addresses; support must not confirm existence even when the delivery record contains a row.
- Federated users: explain that their credentials and verification email are managed by their identity provider, not Parthenon.
- Never quote the integration configuration, credential state beyond configured/not configured, provider error internals, or any link/token.
