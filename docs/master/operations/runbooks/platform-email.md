# Runbook: Platform Email Integration

Operator triage for the platform-scoped sender that carries registration verification, password reset, password-changed notices and test sends. Everything happens inside **Control Center**; Agent Runtime and Communication Hub gain no events, endpoints or dashboards.

**Who** — a root-tenant member holding a platform role with platform settings manage. Tenant administrators cannot see or change this surface and must not be given access to it.

**The failure mode to design for:** platform mail is dead, so registration has closed and newly registered users are stuck at the sign-in gate — while existing verified accounts and OIDC-federated sign-in keep working, so the outage goes unnoticed.

---

## Precondition — configure and test before relying on self-serve registration

Platform email is an **admission dependency**, not an optional convenience.

- Self-serve registration is offered **only** while the integration is configured, enabled and not known-failing. Otherwise it is refused up front for every visitor with one honest message, and **no account is written**.
- A platform-issued account cannot sign in until its address is verified.
- Registration technically opens once the integration is configured, enabled and not known-failing — but treat a **successful test send** as the real go-live: a configured-but-broken integration can still register users it cannot email.
- Existing verified accounts and OIDC-federated sign-in are unaffected, so check this surface before concluding "the platform is fine".

Deployment-side ordering and prerequisites: [../../deployment/operational-runbooks.md](../../deployment/operational-runbooks.md) §14. Rollback: [../../deployment/rollback/platform-account-lifecycle.md](../../deployment/rollback/platform-account-lifecycle.md#platform-email-integration).

---

## Configure

1. Open Platform Settings and find the Platform Email card (beside the tenancy switch; it is independent of that switch).
2. Choose the provider family: SMTP relay, SendGrid or Resend — the same families the platform already supports.
3. Enter the sender address and optional sender name. For SMTP add relay host, port, username and TLS mode; for SendGrid/Resend enter the API key.
4. Enter the credential. It is write-only: after saving, the screen shows only *configured*, never the value.
5. Save. The card should read **configured but not yet verified** with the sender and provider shown.
6. Reopening pre-populates every non-secret field; the credential field is blank and marked configured. Leaving it blank preserves the stored credential; a new value replaces it and is never echoed.

Never create a tenant notification channel or a channel-id platform setting for this mail — a reset request arrives before any tenant context exists.

## Test

1. Use Send Test and enter an address you control.
2. Read the true outcome. Success shows delivered with the time and moves status to **working**; failure shows the provider reason and moves to **failing**.
3. A test against a not-configured or disabled integration is refused; configure or enable first.
4. Every test is recorded as a delivery attempt with consumer `test_send` and audited with the actor, recipient and outcome — never the credential.

## Read status

| State | Meaning | Registration | Action |
|---|---|---|---|
| **Not configured** | No integration, or disabled. Sends nothing. | **Closed** — refused for every visitor | Configure or enable it |
| **Configured — not yet verified** | Saved, enabled, no successful send ever recorded | Open, but unproven | Send a test; do not assume it works |
| **Working** | Most recent recorded attempt succeeded; last-success time shown | Open | Monitor |
| **Failing** | Most recent recorded attempt failed; failure time and reason shown | **Closed** — refused for every visitor | Read the reason, fix provider/credential/egress, then test |

Status is derived from real attempts — there is no field to set by hand, so "configured" can never be mistaken for "working". Registration follows this table automatically; there is no separate switch.

## Disable

- Keeps the configuration and credential but sends nothing; status reads **not configured**.
- **Self-serve registration closes immediately** and unverified users cannot sign in; existing verified and federated users are unaffected.
- Use it to stop mail deliberately during an incident or rollout without losing the configuration.
- Re-enabling restores the configuration; send a test to reopen registration with confidence.

## Remove

- Removal requires explicit confirmation and destroys the credential with the integration.
- Afterwards the card reads **not configured**, self-serve registration is closed, and a new integration can be configured from scratch.
- Historical delivery records survive with a cleared integration reference, so "we sent it at the time" stays answerable.
- Prefer disable for a temporary outage; remove only when the provider relationship or configuration is being retired.

---

## Triage

### Route shows "not configured" after a successful save

The request was swallowed as a setting-by-key read — router registration order is wrong (generic platform settings router before the email-integration router). A build defect, not operator configuration: ship the build that registers the integration router first. Do not rename the route or write a setting key.

### Existing user locked out immediately after upgrade

Users who could sign in before the release are refused as *email not verified*; their row reads unverified although they predate the gate. This is a **migration incident**, not a gate fault: confirm the release revision is applied and that the grandfathering backfill ran, then correct the data through the sanctioned migration/repair process — never by disabling the gate or writing ad-hoc updates. Record affected accounts and check `PlatformEmailSignInSuccessDrop`. Do not "unverify" anyone to compensate.

### Everything was working and now sends fail

Check, in order: derived state (`failing` vs `not_configured`); the newest failed delivery row's reason; provider status page, quota and rate limits; egress from the Control Center workload (SMTP 587/465, HTTPS 443); credential decrypt failures (a changed `CREDENTIAL_VAULT_KEY` or a vault restore makes every send fail while the surface still reads configured). Repair, then send a test. Sends are single-attempt with no silent retry — users see "could not be sent", never a false success.

### Verification link expired, used, superseded or never arrived

- Check the integration state first: not configured or failing means no mail for anyone.
- Then check the delivery record. `delivered` means the provider accepted it — check spam/quarantine, corporate filtering, sender reputation, address typos. `failed` is a provider problem. `unavailable` or a missing row means nothing was sent (not configured/disabled, or the request was throttled).
- A wrong `FRONTEND_BASE_URL` produces a valid token in an unusable link; fix the variable and have the user resend.
- Links live 24 hours, are single use, and a newer resend supersedes older links. There is no manual "mark verified" path — do not edit rows to force a verification.

### Support lookup

1. Query the platform delivery record by recipient and date; note consumer, status, timestamps, failure reason and correlation id.
2. Take the delivery id into `control-center.log` for the dispatch line; take the correlation id to the verification/reset request row and its audit event.
3. The delivery record is authoritative for "did it send, and why not?". Never ask an operator to read a credential back, and never paste a credential, link or token into a ticket.

---

## What to tell a user who cannot sign in because their email is unverified

- "Your account and workspace were created, but you need to confirm your email address before you can sign in." Do **not** claim the email was sent if the delivery record says it was not — say it could not be sent and offer a resend.
- Point them at the **resend** action on the sign-in refusal or check-email screen; resends are throttled, so tell them to wait if asked to try again later.
- If their link is expired or already used, tell them to request a new one; the newest link supersedes older ones.
- For password reset, state that reset mail may be unavailable for everyone right now; completing a reset does **not** verify the address, so they must also verify before signing in.
- **Never reveal whether an address has an account** — the reset confirmation is identical for known and unknown addresses.
- Federated users: their credentials and verification mail are managed by their identity provider, not Parthenon.
- Never quote the integration configuration, credential state beyond configured/not configured, provider error internals, or any link/token.

---

## Signals and escalation

- Alerts: `PlatformEmailIntegrationFailing`, `PlatformEmailIntegrationUnavailable`, `PlatformEmailNoSuccessfulSend24h`, `PlatformEmailRegistrationClosed`, `PlatformEmailUnverifiedSignInSpike`, `PlatformEmailVerificationCompletionDrop`, `PlatformEmailSignInSuccessDrop`, `PlatformEmailDeliveryFailureRate`, `PlatformEmailVerificationRefusalSpike`, `PlatformEmailCredentialUndecryptable` — see [../monitoring-alerts.md](../monitoring-alerts.md) (Platform Email and Account Lifecycle Alerts).
- Dashboards: [../monitoring-dashboards.md](../monitoring-dashboards.md) (Platform Email and Account Lifecycle panel group). Metrics: [../monitoring-metrics.md](../monitoring-metrics.md).
- Escalate as a **key-custody incident** on sustained credential decrypt failures, and as a **migration incident** on a post-upgrade lockout. Never "fix" a closed registration by bypassing the gate — there is no supported way to register without a sendable integration.
