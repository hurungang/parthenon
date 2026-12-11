# Runbook: Account Recovery (Platform Password Reset & Change)

Operator triage for the platform-issued credential lifecycle: self-service reset from the sign-in page, signed-in password change, the password-changed notice, and account-wide session invalidation. Everything happens inside **Control Center**; Agent Runtime and Communication Hub gain no new events, endpoints or dashboards.

Mail is carried by the singleton **platform email integration** — never a tenant channel. The operational failure mode to design for is not "email is slow" but **"nobody can recover an account and no one notices"**: existing verified accounts keep signing in while every recovery path is closed.

**Ground rules**

- Never ask for or record a user's password or reset link; never send a link from an operator mailbox.
- Never tell a requester whether an address has an account. The reset confirmation is identical for matching and non-matching addresses by design.
- Never paste a token, link or password material into a ticket, chat or incident timeline.
- Never edit or delete reset rows to bypass throttling — that destroys both the throttle evidence and the audit trail.

---

## Symptoms

- Users cannot recover a platform-issued password.
- The forgot-password page shows an "email unavailable" state.
- Reset links never arrive.
- A reset completes but old sessions keep working.
- A shared network reports "try again later" en masse.

---

## Triage order

### 1. Is recovery available at all?

Read the platform email integration state (Platform Settings → Platform Email) and the public password-reset capability probe (no token required; it reports email availability and the link lifetime). A `not_configured` or `failing` state means every self-serve recovery is refused and self-serve registration is closed.

Fix by following [platform-email.md](platform-email.md) — configure, test, repair — until the state reads **working** and the probe reports available. Then confirm a `password_reset` delivery record appears for a test reset.

### 2. Is mail leaving?

| Evidence | Meaning |
|---|---|
| Delivery record `delivered` | The provider accepted it — check spam/quarantine, corporate filtering, sender reputation, address normalisation |
| Delivery record `failed` | Provider problem: credential, quota, rate limit, TLS/port, or sender not verified at the provider. See [platform-email.md](platform-email.md) |
| Delivery record `unavailable` (null integration) | No integration was configured, or it was disabled |
| No record at all | The request was suppressed or throttled before dispatch (no account, invalid address, throttle, federated-only address) — expected behaviour, and the operator must not tell the user which |

Also confirm `FRONTEND_BASE_URL` on Control Center is the public Web UI origin: a wrong value produces a valid token in an unusable link.

### 3. Is the user merely throttled, or is the link expired/used?

- Check the throttle rate by scope. `source` throttling usually means shared egress (an office NAT) — wait out the retry hint or have them retry from another network. `account` throttling means repeated requests against one address.
- Check the request status and age against the configured lifetime. Links are single-use and short-lived; a newer request supersedes an older one. A link reported as used without the user acting suggests a mail-security scanner that prefetches links.
- Throttling is not a lockout: nothing is broken server-side, and the user should simply retry after the indicated window.

### 4. Did the credential actually change?

Check the account's credential generation and the change/invalidation timestamps, plus the `password_reset_completed` / `password_changed` audit rows. A missing audit row means the write did not commit. A successful reset never returns a session; a signed-in change keeps the acting session and ends the others — that asymmetry is by design.

### 5. Did invalidation take effect?

Confirm a token captured before the reset is refused by an ordinary authenticated call. If it still works, work outward: does the validating tier compare the credential generation? Is any validity cached? Is Communication Hub obtaining platform-token validity from Control Center rather than checking locally? Expect legacy tokens without the claim to read as generation zero and be refused once the generation is ≥ 1.

Any reset that does not end every session, or invalidation that is not effective on the next validation, is a **security defect** — treat it as an incident, not a bug.

---

## Federated accounts

Federated-only addresses are directed to their identity provider: no reset row is created and no mail is sent. The client-side hiding of the change entry is convenience only; the server refusal is authoritative. An account with **both** a platform credential and a federated identity legitimately uses the platform path — verify against the account record rather than assuming from the sign-in method the user reports.

---

## Documented administrator fallback for a locked-out user

There is **no administrator-driven password reset**, and no operator may set, learn or hand over a user's password.

1. Repair or configure the platform email integration and send a test until it reads **working**.
2. Have the user request a new link — a fresh request supersedes the older one. If their address is unverified, they must verify first: reset never bypasses the sign-in verification gate.
3. If email cannot be restored, the account **cannot be recovered through the product**: escalate as a platform incident, tell the user plainly, and do not improvise an out-of-band credential handoff.
4. Federated accounts are routed to their identity provider instead.

Deployment-side ordering, the credential-generation rollback caveat and the 8-hour platform-token lifetime are in [../../deployment/operational-runbooks.md](../../deployment/operational-runbooks.md) §15; the rollback procedure is [../../deployment/rollback/platform-account-lifecycle.md](../../deployment/rollback/platform-account-lifecycle.md#platform-user-password-reset-and-change).

---

## Escalate

- Any reset that fails to end all sessions, or invalidation not effective on the next validation — security incident.
- Email unavailability that cannot be repaired within the recovery expectation — platform incident with the documented fallback.
- **Immediately**, with containment and credential rotation, any evidence that a token, link or password material reached a log, trace, delivery record or support artefact.

## Signals

- Alerts: `PlatformEmailIntegrationUnavailable`, `PasswordResetDeliveryFailureSpike`, `PasswordResetRedemptionFailureSpike`, `PasswordResetThrottleSurge`, `PlatformTokenGenerationRejectSustained` — see [../monitoring-alerts.md](../monitoring-alerts.md).
- Dashboard: [../monitoring-dashboards.md](../monitoring-dashboards.md) (Platform Email and Account Lifecycle panel group).
- Log events: `password.reset.*`, `password.change.*`, `platform_email.*` — see [../logging-security.md](../logging-security.md) (Platform Account Lifecycle Log Events). Agent Runtime and Communication Hub show no lifecycle events; a stale token there is only an ordinary authentication rejection.
