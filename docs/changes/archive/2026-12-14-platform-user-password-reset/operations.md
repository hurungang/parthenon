# Operations Notes: Platform User Password Reset & Change

What an operator must watch and do when the platform-issued credential lifecycle (reset, change, change-notification, session invalidation) is live. Everything here happens inside **Control Center**; Agent Runtime and Communication Hub gain no new events, endpoints or dashboards. Email is the only external dependency and it is **operator-owned** through the singleton **platform email integration** (`PlatformMailDispatcher` + `PlatformEmailDelivery`); it is a hard precondition for self-serve onboarding and for reset mail to reach anyone. The operational failure mode to design for is not "email is slow" but "nobody can recover an account and no one notices".

Series marked *proposed* have no dedicated OTel counter yet and must be derived from the log events in [Logging](#logging) until the counter ships.

---

## Monitoring

### Signals

| Signal | Series | Why it matters |
|---|---|---|
| Reset requests issued | `password_reset.request_total{outcome}` — `issued`, `no_account`, `federated_directed`, `throttled_account`, `throttled_source`, `invalid_address` | The front door of recovery. `issued` collapsing to zero with traffic present is a silent outage; a rising `no_account` share is enumeration attempts |
| Resets redeemed | `password_reset.redeem_total{outcome}` — `success`, `expired`, `consumed`, `unusable`, `rule_rejected`, `throttled` | Funnel endpoint; confirms links actually convert |
| Resets expired unconsumed | `password_reset.expired_total` (derived: pending request past its lifetime) | Distinguishes "links are not arriving" from "links are arriving too late" (mail delay vs link lifetime) |
| Redemption success ratio | derived: `success / redeem_total` (min 20 attempts) | The primary health number for the flow; a drop means links are dead on arrival or the origin in the mail is wrong |
| Change attempts | `password_change_total{outcome}` — `success`, `wrong_current`, `federated_refused`, `rule_rejected`, `throttled` | `wrong_current` spikes are user error or credential confusion; `federated_refused` should be near zero once the UI hides the entry |
| Throttle activations | `password_reset.throttle_total{scope}` — `account`, `source` | Sustained `source` throttling is a shared-egress (office NAT) symptom or an abuse burst; `account` throttling is reset-bombing against one address |
| Email delivery success/failure | Platform email series: `platform_email.attempt_total{consumer,outcome}` with consumer `password_reset` / `password_changed`, `platform_email.last_success_age_seconds`, `platform_email.last_failure_age_seconds` (derived from the platform delivery record until counters ship) | Recovery is only as good as delivery; this is the same platform mail path every lifecycle message uses, not a parallel pipeline |
| Platform email integration availability | Derived state gauge `platform_email.integration_state{state}` — `not_configured`, `configured_unverified`, `working`, `failing` | **The single most important signal in this change.** A non-working state means reset mail cannot be sent (and self-serve registration is closed) while sign-in for verified accounts still works, so nothing else looks wrong |
| Stale-credential rejections | `auth.platform.generation_reject_total{tier}` — platform-tier tokens refused because their generation is older than the account's | Proves invalidation is being enforced. Small, decaying bumps right after resets/changes are correct; sustained volume unrelated to reset activity means a validating path is misbehaving |

### Privacy constraint on these metrics

- **No per-account, per-address or per-request labels.** No `email`, `account_id`, `request_id` or free-form label on any lifecycle series; every series is aggregate.
- Outcome splits (`no_account` vs `issued`) are legitimate **internal** signals, but they must never be rendered into a user-visible surface, an unauthenticated API, or a shared external status page. Anything a requester can observe must be identical for an existing and a non-existing address.
- Per-account detail belongs in the root-tenant audit rows and delivery records, which are access-controlled — not in metrics and not in dashboards shared beyond the platform operator group.
- Do not build a "which accounts are locked out" query into a dashboard; that is an incident investigation performed against audit records, on purpose, by a named operator.

### Alerts

| Alert | Condition | Severity | First action |
|---|---|---|---|
| `PlatformEmailIntegrationUnavailable` | Derived platform email state is `not_configured` or `failing` for 5 min, or the capability probe reports unavailable | Critical | Every self-serve recovery is refused and self-serve registration is closed. Configure, repair or re-test the platform email integration; see [account-recovery runbook](../../master/operations/runbooks/account-recovery.md) |
| `PasswordResetDeliveryFailureSpike` | `failed / (delivered + failed) > 0.10` for 15 min (min 10 attempts) with consumer `password_reset` | Warning | Provider outage, throttling or credential failure. Check the integration's last failure reason and provider status; expect honest per-user "could not be sent" messages |
| `PasswordResetRedemptionFailureSpike` | redemption success ratio < 0.70 for 15 min (min 20 attempts) | Warning | Split by outcome: `expired` → mail delay or scanner prefetch; `consumed` → prefetch or reused links; `unusable` → malformed/wrong-origin links; `rule_rejected` → copy/rule mismatch |
| `PasswordResetThrottleSurge` | `rate(password_reset.throttle_total) > baseline` for 10 min | Warning | Separate `source` (shared egress, raise the limit or ask the user to retry from another network) from `account` (targeted reset bombing — review audit rows) |
| `PlatformTokenGenerationRejectSustained` | `rate(auth.platform.generation_reject_total) > baseline` for 10 min with no corresponding reset/change volume | Warning | Users are being signed out unexpectedly, or a validating path is stale. Check that AR and CH resolve validity through Control Center and that nothing caches a "valid" answer |

### Dashboard

Add a **Platform Account Lifecycle** panel group to the *Super Admin & Auth Pipeline* dashboard: request → redeem funnel, outcome split for both flows, redemption success ratio, throttle rate by scope, delivery success ratio by consumer, the platform email integration state as a red/green stat, and generation rejections overlaid on reset/change volume.

---

## Logging

All lifecycle events are written by Control Center to `backend/logs/control-center.log` (container stdout / Loki `{service="control-center"}`). Event stems below are the log-derived source for the *proposed* series.

| Flow | Event | Level | Fields |
|---|---|---|---|
| Reset requested, mail attempted | `password.reset.requested` | INFO | `request_id`, `account_id` (UUID only), `source`, `delivery_outcome` (`sent`/`unavailable`/`failed`) |
| Reset request suppressed | `password.reset.suppressed` | INFO | `request_id` (absent), `reason` (`no_account`/`invalid_address`), `source` |
| Reset request throttled | `password.reset.throttled` | WARN | `scope` (`account`/`source`), `retry_after_s` |
| Federated-only address directed away | `password.reset.federated_directed` | INFO | `account_id`, `source` |
| Reset redeemed | `password.reset.redeemed` | INFO | `request_id`, `account_id`, `generation_advanced=true`, `delivery_outcome` for the change notice |
| Redemption refused | `password.reset.redeem_refused` | WARN | `reason` (`expired`/`consumed`/`unusable`/`rule_rejected`/`throttled`), `request_id` when resolvable, `rules_failed[]` (rule names only) |
| Password changed (signed in) | `password.change.completed` | INFO | `account_id`, `generation_advanced=true`, `delivery_outcome` |
| Password change refused | `password.change.refused` | WARN | `reason` (`wrong_current`/`federated`/`rule_rejected`/`throttled`), `rules_failed[]` |
| Mail dispatched | `platform_email.dispatch.completed` | INFO/WARN | `delivery_id`, `integration_id`, `consumer` (`password_reset`/`password_changed`), `provider_family`, outcome, reason code, duration |
| Platform email integration saved/tested | `platform_email.integration.saved` / `platform_email.integration.tested` | INFO/WARN | provider family, sender address, changed key names only, actor, derived state before/after |
| Stale credential rejected | existing `auth.pipeline.decision` | INFO | `tier`, `outcome=denied`, `reason=stale_generation` on the platform tier |

### Redaction — hard rule, no exceptions

- The raw reset token exists only in memory between issuance and provider dispatch, plus the rendered mail body. It must never appear in a log line at any level, a trace attribute or span event, an exception message, a metric label, a delivery record, or a support ticket.
- The reset link must never be logged. Because the link carries the token in a URL, **edge / reverse-proxy access logs and frontend analytics must not record the reset page URL with its query string** — strip or mask it. The token is submitted to Control Center in a request body, and request bodies are never logged for these routes.
- The persisted delivery record is a `PlatformEmailDelivery` and has **no body column at all**. It carries consumer, recipient, sender, status, failure reason and timestamps — never a link, token, digest or recipient-specific secret. This is the structural reason a live credential can never be cloned into a delivery row.
- No password material anywhere: no plaintext password, no hash, no length/prefix hints, no candidate value echoed in a validation error. Password-rule rejections log rule names.
- Token digests are also not loggable — a digest is a pointer to a live credential.
- Provider errors are recorded as status/message only. If a provider echoes the submitted body in an error, the echo is dropped before persistence; the redacted body and the error field must never carry it.
- Unknown-address vs existing-address may be distinguished **inside** this log stream (operators already hold database access); that distinction must never cross into any response, notification, header or user-visible surface.

### Where to look, and where not to

- `backend/logs/control-center.log` — everything: request, refusal, redemption, change, dispatch, integration configuration/test, stale-generation rejection.
- `agent-runtime.log` and `communication-hub.log` — **no new events, by design.** A stale token surfaces there only as an ordinary authentication rejection. Do not treat AR/CH rejection lines as the source of truth for an invalidation problem, and do not add lifecycle correlation to those services.
- Root-tenant audit rows (`password_reset_requested`, `password_reset_completed`, `password_reset_failed`, `password_changed`) — the per-account record of record, including source and coarse context, never token, digest or link.
- Platform delivery records (`PlatformEmailDelivery`) with consumer `password_reset` / `password_changed` — one immutable row per attempt, metadata only (no body), provider error.

---

## Common Issues

### 1. Platform email integration not configured, disabled or failing

**Symptom** — The forgot-password page renders its "email unavailable" state before the user submits; a reset request is acknowledged but no mail is produced; `PlatformEmailIntegrationUnavailable` fires. Sign-in for existing verified accounts and OIDC keep working, so the incident is invisible unless someone tries to recover.

**Diagnosis** — Platform Settings → Platform Email shows *not configured* (no integration or a disabled one) or *failing* (the latest terminal attempt failed). There is no channel to designate and no channel-id setting: the singleton integration is the only mail configuration. A configured-but-untested integration reads *configured but not verified* and has never proven it can send.

**Fix** — Configure or re-enable the platform email integration, repair the provider credential/egress as needed, and send a test until it reads **working**. Then confirm the capability probe reports available and that a `password_reset` delivery record appears for a test reset. Never fall back to a tenant notification channel: reset requests arrive before any tenant context exists.

**Administrator fallback** — There is no administrator-driven reset, and an operator must never set, learn or hand over a user's password. The documented path is: repair or configure the integration, then have the user request a new link (a fresh request supersedes the old one). If email cannot be restored, the account cannot be recovered through the product — escalate as a platform incident, tell the user plainly, and do not improvise an out-of-band credential handoff. Federated accounts are routed to their identity provider instead.

### 2. Email provider outage or throttling

**Symptom** — The request completes, but the user is told the email could not be sent; platform delivery records are `failed` with a provider error; the flow never claims success. Provider-side throttling produces the same per-attempt failure.

**Diagnosis** — Provider status page, credential/API-key rotation, plan quota, per-provider rate limits or SMTP relay limits; `PasswordResetDeliveryFailureSpike` and the integration's last failure reason. Volume alone is not the signal: requests that were suppressed or throttled also produce no mail, and they show as `suppressed`/`throttled`, never as delivery failures.

**Fix** — Rotate or repair the integration credential, restore quota or provider access, then send a test and confirm a `delivered` record. Users re-request; suspended attempts do not need replaying.

### 3. Link expired or already used

**Symptom** — The redemption page reports expired or used; audit shows `password_reset_failed`; the request row is `expired`, `consumed` or superseded.

**Diagnosis** — Expected behaviour, not an incident: links are single-use and short-lived, and a newer request supersedes an older one. Check the request's creation time against the configured lifetime and whether a later request exists for the same account. If a link is reported as *used* without the user acting, suspect a mail-security scanner that prefetches links.

**Fix** — None; the user requests a new link. Only investigate as an incident if the failure ratio is abnormal (`PasswordResetRedemptionFailureSpike`).

### 4. User says the link never arrived (deliverability)

**Symptom** — The user has no mail; the system may show a delivered attempt, a failed attempt, or no attempt at all.

**Diagnosis, in order** — (a) Is there a pending request row for that account? If not, the request was suppressed (no platform account, invalid address, throttled, or a federated-only address) — expected behaviour, and the operator must not tell the user which. (b) Is there a delivery record? `delivered` means the provider accepted it: check spam/quarantine, corporate filtering, sender reputation, and address normalisation or a typo. (c) `failed`: provider problem — see issue 2. (d) No record at all: no working platform email integration — see issue 1. (e) Did the link arrive but point at the wrong host? Check `FRONTEND_BASE_URL` on Control Center; a wrong origin makes a valid link unusable.

**Fix** — Deliverability work at the provider (sender allowlist, SPF/DKIM at the provider, corporate filter exemption), applied to the integration's sender identity. For a mistyped address there is nothing to fix server-side; the user re-requests with the correct address. Operators never forward or re-send the link manually.

### 5. Account "locked out" after repeated attempts

**Symptom** — "Try again later" on the request form; 429 on redemption or change; no mail generated.

**Diagnosis** — This is throttling, not a lockout. Per-account limiting is derived from the timestamps of existing request rows, so a burst of requests also throttles the account itself; per-source limiting uses the same sliding window as registration and returns 429. Check `password_reset.throttle_total{scope}` — a whole office behind one egress address shows as `source`.

**Fix** — Wait out the window indicated by the retry hint. If a shared network is the cause, raise the per-source limit or have the user retry from another network. Do not edit or delete reset rows to bypass the limit — that destroys both the throttle evidence and the audit trail.

### 6. Federated user on the wrong path

**Symptom** — A reset request for a federated-only address returns "continue with your identity provider"; the change surface refuses with the provider-owned-credential code; the change entry is hidden from the account menu but direct navigation still refuses.

**Diagnosis** — Expected by design: federated credentials belong to the provider, so no reset row is created and no mail is sent. The client-side hiding is convenience only; the server refusal is authoritative.

**Fix** — Direct the user to their identity provider. No operator action. Note that an account with *both* a platform credential and a federated identity legitimately uses the platform path — verify against the account record rather than assuming from the sign-in method the user reports.

### 7. Sessions not invalidated

**Symptom** — After a reset or change, another device — or the browser that performed the reset — keeps working with a pre-change token.

**Diagnosis** — Work outward: (a) Did the credential generation actually advance? Check the account's generation and change/invalidation timestamps plus the `password_reset_completed` / `password_changed` audit rows; a missing audit row means the write did not commit. (b) Does the validating tier compare the generation? Tokens without the claim read as generation zero, so once the generation is ≥ 1 a legacy token must be refused — if it still works, that tier skips the comparison. (c) Is any validity cached? No cache is intended; a cached "valid" answer outlives the change. Communication Hub must obtain platform-token validity from Control Center rather than checking locally. (d) Is it a cached UI session rather than the token? Confirm with an ordinary authenticated call using the old token.

**Fix** — Route the failing tier through Control Center's generation check and remove any cached validity. Expect asymmetry by design: a change re-mints the acting session (that one keeps working) while a reset ends every session — a still-working session after a *reset* is the same defect, not expected behaviour.

**Escalation** — Any reset that does not end every session, and any invalidation that is not effective on the next validation, is a security defect: treat as an incident, not a bug.

---

## Master Operations Update Instructions

| File | Add |
|---|---|
| `docs/master/operations/monitoring-metrics.md` | A **Platform Account Lifecycle** block in the component table: request outcomes, redemption outcomes and success ratio, expired unconsumed, change outcomes, throttle by scope, platform email delivery attempts/outcomes by consumer (`password_reset`/`password_changed`) with `platform_email.integration_state`, `auth.platform.generation_reject_total`. Add the aggregate-only privacy note to that block |
| `docs/master/operations/monitoring-alerts.md` | A **Platform Account Lifecycle Alerts** table with `PlatformEmailIntegrationUnavailable` (Critical), `PasswordResetDeliveryFailureSpike`, `PasswordResetRedemptionFailureSpike`, `PasswordResetThrottleSurge`, `PlatformTokenGenerationRejectSustained` (Warning), each pointing at the runbook |
| `docs/master/operations/monitoring-dashboards.md` | A **Platform Account Lifecycle** panel group under *Super Admin & Auth Pipeline*: funnel, outcome split, redemption success ratio, throttle rate by scope, delivery success by consumer, platform email integration state stat, generation rejections vs reset volume |
| `docs/master/operations/logging-security.md` | A **Platform Account Lifecycle Log Events** section beside the OIDC identity events: the event table from [Logging](#logging), the redaction rules (token, link, digest, password, no persisted body, reset-URL query string), and the "Control Center only — AR/CH unchanged" note with query hints |
| `docs/master/operations/logging.md` | A pointer in the topic index to the new section in `logging-security.md` |
| `docs/master/operations/monitoring.md` | A **Platform Account Lifecycle** forwarding-pointer entry to the metric/alert/dashboard additions above |
| `docs/master/operations/runbooks/account-recovery.md` **(new)** | The short runbook below |
| `docs/master/operations/README.md` | A Runbooks table row (`account-recovery.md`) triggering on "cannot recover a password; forgot-password shows unavailable; link never arrives; reset done but old sessions still work"; a Log Sources sentence pointing at the lifecycle events; a readiness line: account recovery is ready when the platform email integration state is working, the capability probe reports available, and the most recent delivery attempt succeeded |

Do not add lifecycle content to the Agent Runtime or Communication Hub pages, and do not duplicate the deployment-side administrator-fallback text — link to it instead.

### Runbook to write into `runbooks/account-recovery.md`

**Symptoms** — Users cannot recover a platform-issued password; the reset page shows unavailable; links never arrive; a reset completes but old sessions keep working; a network reports "try again later" en masse.

**Triage order** — (1) Is recovery available at all? Platform email integration state and capability probe; if unavailable, follow the platform-integration configure/test/repair steps and the administrator fallback. (2) Is mail leaving? Delivery records for the request, failure ratio, integration last-failure reason, provider status. (3) Is the user merely throttled, or is the link expired/used? Throttle rate by scope, request status, request age vs lifetime. (4) Did the credential actually change? Account generation plus the completed/reset audit rows. (5) Did invalidation take effect? Confirm a known pre-change token is refused by an ordinary authenticated call; if it still works, escalate as a security incident.

**Do nots** — never ask for or record a user's password or reset link; never send a link from an operator mailbox; never edit throttling or reset rows to force a path; never paste a token or link into a ticket, chat or incident timeline.

**Escalate** — any reset that fails to end all sessions; email unavailability that cannot be repaired within the recovery expectation; and — immediately, with containment and credential rotation — any evidence that a token, link or password material reached a log, trace, delivery record or support artefact.
