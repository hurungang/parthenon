# Test Plan: Platform Email Integration

Scope: a **platform-scoped singleton email integration** owned by platform settings — its own entity, a
platform-scope (tenant-less) credential envelope, a **derived** four-state availability, a platform-scoped
delivery record and a test send — plus the two consumers it unblocks: **email verification at self-serve
registration** and the **carriage** of password-reset / password-changed mail owned by
`platform-user-password-reset`.

**Verification is a hard gate, not an advisory state.** This is the governing product decision for every
verification scenario below: a self-serve registration creates the account, workspace and root membership in
one commit but returns **no access token and no session**, and a platform-issued account that is `unverified`
**cannot sign in and has no usable workspace**. Consequently self-serve registration is offered only while the
platform integration can send; when it cannot, registration is refused before any write. There is no
"unverified but usable" state, no dismissible account-settings prompt, and no advisory banner model to test —
an unverified account never reaches a workspace surface to see one.

This plan maps to `prd.md` acceptance criteria and to the binding decisions in `tech-spec.md` /
`architecture.md` / `data-model.md` / `implementation-plan.md`. All of those documents reflect the hard-gate
decision; if any wording drifts apart during implementation, `prd.md` and `architecture.md` are authoritative.

**Deliberately out of scope here** (covered by `docs/changes/platform-user-password-reset/test-plan.md`):
reset-token lifetime and single-use, reset throttling, password policy, `credential_version` session
invalidation, the authenticated change flow, and cross-workspace session behaviour. This plan tests only
**where reset/change mail is carried from** and that the predecessor's semantics are untouched.

**Provider traffic rule for every automated layer:** all provider sends are faked/stubbed at the provider
boundary (the existing SMTP / SendGrid / Resend provider contract) or through an outbound test double. No
test may send real email. The single real-backend E2E configures a stub provider / local capture mailbox so
it exercises the real HTTP + real database path without real outbound mail.

---

## Pre-Test Checklist (Database Change — `has_db_changes: true`)

This change adds four new tables (`platform_email_integrations`, `platform_email_integration_properties`,
`platform_email_deliveries`, `email_verification_requests`), two `platform_users` columns (`email_status`,
`email_verified_at`), seven `TenantAuditEventType` members, and one `secret_registry` location. The schema
**must** be current before any layer runs.

- [ ] `python -m alembic current` (from `backend/`) equals the newest file in `backend/alembic/versions/`.
- [ ] `python -m alembic upgrade head` applied; re-run `current` to confirm the change head.
- [ ] Downgrade one revision then `upgrade head` round-trips on a scratch DB (reversible downgrade proven).
- [ ] Test fixture applies migrations so the test DB schema matches the migrated schema (no `create_all`
      divergence — the singleton constraint and enum members must come from the migration).
- [ ] Existing `platform_users` rows backfilled to `email_status = verified` with
      `email_verified_at` populated (grandfathering) — asserted against a real pre-populated row.
- [ ] New secret location resolves through `secret_registry.require()` with a **null tenant id**.
- [ ] Application stack healthy (`/start-app`) before E2E and real-backend runs; a 500 on
      `/platform/settings/email-integration` is almost certainly an unapplied migration or route-ordering bug.

Schema and constraint verification is done with **real database queries / reflection**, never mocks, so a
mocked suite cannot mask an unapplied migration.

---

## Test Strategy

1. **Backend unit tests** — provider-family validation, credential preservation vs replacement, property
   reconciliation, availability precedence (all five rules + tie-break + scope isolation), token digest
   determinism and keyed purpose separation, expiry/throttle derivation, dispatcher outcome mapping for
   every failure mode, secret helper round-trip and AAD record-binding, audit payload shape, the
   registration **availability gate decision** (open only when configured + enabled + not known-failing) and
   the **sign-in admission decision** (verified / `email_not_verified` / federated bypass / generic wrong
   password).
2. **Backend integration / API tests (real DB session)** — route CRUD (`GET`/`PUT`/`DELETE`),
   test-send, delivery record filters, permission guards, route-ordering resolution, schema constraints
   (singleton, unique `(integration, key)`, unique token digest, `ON DELETE SET NULL` on delivery
   `integration_id`), migration backfill, refusal-before-write for a closed registration gate, admission
   refusal with **no token minted**, and end-to-end write-side effects asserted against **real rows**
   (`PlatformEmailDelivery` present, **no** `NotificationLog` / `NotificationChannel` row created).
3. **Frontend component tests (Vitest + React Query harness)** — four availability states on the card,
   dialog populate/preserve/replace/validation, test-send outcome, delivery table, remove/disable
   confirmation, sign-up → **check-email with no token stored**, registration-unavailable state, blocked
   sign-in with resend, verification result panels (success/expired/used/missing token), reset-completed
   still unverified, absence of any dismissible unverified prompt, i18n `t()` coverage, cache invalidation
   (no manual reload).
4. **E2E (Playwright)** — mocked-route operator and visitor flows for speed **and at least one real-backend
   scenario (no `page.route()` mocks)** labelled `Real Backend Integration - platform email`, covering
   configure → register (no session) → blocked sign-in → capture token from a stub mailbox → confirm → sign in
   succeeds, against the migrated stack.
5. **Manual exploratory** — operator first-run walkthrough under 10 minutes, provider failure reproduction,
   email-down degradation (including a closed registration gate) across all dependent surfaces, tenancy
   on/off parity, federated-user routing.

All layers must pass 100% before the feature is considered tested.

---

## Coverage Areas

| Area | Why it is critical |
|---|---|
| Integration CRUD (create/read/update/disable/remove/recreate) | The single sender every lifecycle message depends on; a broken save means no mail. |
| Credential protection (platform scope, secret registry, configured indicator) | A copy of the database must reveal nothing usable; disclosure is the epic's top security goal. |
| Credential preservation on update (omit → keep; supply → replace, never echoed) | The most common secret-handling regression; silently wiping a credential breaks mail with no error. |
| Derived availability precedence (4 states, no stored status) | The product's honesty promise: "configured" must never render as "working". |
| Test send (success/failure → status move, one attempt row) | The operator's only proof the integration works; must reflect the true outcome. |
| Provider reuse seam without channel/tenant (`NotificationChannel`, `NotificationLog`) | Reuse must not smuggle platform mail into tenant-owned tables — a boundary violation. |
| Platform delivery record (append-only, metadata only, survives removal) | Support's answer to "did it send, and why not?"; must never hold body/link/token/credential. |
| Route ordering (`/platform/settings/email-integration` vs `/platform/settings/{key}`) | A swallowed route returns a setting 404 and blocks the entire capability. |
| Permissions & tenant isolation; tenancy on/off parity | Tenant admins must learn nothing; platform mail must not depend on `multi_tenancy_enabled`. |
| **Registration availability gate (refuse before any write)** | Availability is an admission input: offering sign-up we cannot complete creates stranded accounts; a write before the check leaks ghost accounts and workspaces. |
| **No-session registration outcome** | The gate's whole value is lost if registration still mints a token; a token here means an unverified account has workspace access. |
| **Sign-in admission gate (`email_not_verified`, no token)** | The single enforcement point for "unverified cannot use the workspace"; a minted token or a generic-only refusal is a security and usability defect respectively. |
| Verification token lifecycle (digest, single-use, TTL, supersede, throttle) | Core security surface for confirming the registered address. |
| Verification result page states + non-enumerability + no session | Already-used / expired / superseded / unknown tokens must be honest, reveal nothing extra, and never re-admit. |
| Reset / password-changed mail carriage + non-bypass + identical neutral confirmation | Non-enumeration is a product requirement; a reset must not launder an unverified account into a session. |
| Audit (actor, time, outcome; zero credential material) | Compliance trail without becoming a disclosure surface. |
| Frontend state management (React Query invalidation, no session on verification paths) | Stale cards after a dialog and a stored verification token are the classic parent-refresh and secret-hygiene defects. |
| i18n (`t()` coverage for every new string) | Project convention: no hardcoded copy, no missing keys. |
| Migration & schema constraints (real DB, grandfathering) | A mocked suite passes while production is unmigrated or while every pre-existing user is locked out. |

---

## Critical Scenarios (WHEN / THEN)

### A. Integration configuration CRUD

- **WHEN** a platform admin saves a complete SMTP relay configuration (host, port, username, sender
  address, TLS flag, relay password), **THEN** exactly one integration row exists, the property row set
  matches the submitted keys, availability reads `configured_unverified`, and the response shows provider
  family, sender address and a `configured` credential indicator.
- **WHEN** a platform admin saves a complete SendGrid or Resend configuration (API key, sender address,
  optional sender name), **THEN** each succeeds with the same shape, and the selected provider family is
  reported back exactly.
- **WHEN** a save omits the sender address, an SMTP port, or the provider's required non-secret keys,
  or supplies a malformed sender/recipient address or an out-of-range port, **THEN** a specific
  field-level message is returned, **nothing is persisted**, and no half-configured row is left behind.
- **WHEN** a save supplies an unknown provider family or an unknown property key, **THEN** it is
  rejected with an actionable message and no row/property is written.
- **WHEN** a platform admin reopens the integration, **THEN** every non-secret setting is pre-populated
  with its current value, the credential field is **blank** and marked `configured`, and no ciphertext or
  length is present anywhere in the payload.
- **WHEN** an update is saved **without** a credential and one is already stored, **THEN** the stored
  credential is preserved, availability is not reset by the omission, and the response still reports
  `configured`.
- **WHEN** an update is saved **with** a new credential, **THEN** the stored value is replaced, the
  response contains only the `configured` indicator (no value, fragment, prefix or length), and a
  subsequent send uses the new value.
- **WHEN** the provider family or sender identity changes, **THEN** health facts are reset so the
  integration reads `configured_unverified` (a replacement must not inherit `working`); a non-identity
  edit (e.g. relay port) does not falsely reset a proven `working` state.
- **WHEN** the admin disables the integration after explicit confirmation, **THEN** configuration and
  credential are retained, the derived state reads `not configured`, every dependent surface shows the
  honest unavailable message, and re-enabling restores the previous configuration.
- **WHEN** the admin removes the integration after explicit confirmation, **THEN** the row and its
  property rows (and therefore the credential) are deleted, the surface reads `not configured`, historical
  delivery records remain readable with `integration_id` nulled, and a brand-new integration can be
  created from scratch (proving true removal, not a hidden row).
- **WHEN** create, update, disable or remove completes in a dialog, **THEN** the platform settings surface
  reflects the new state **without a manual page reload** (integration query invalidated; card, availability
  and delivery table refetch).

### B. Credential protection & secret registry

- **WHEN** the database is read directly (bypassing the API), **THEN** the credential column holds only an
  envelope ciphertext — no plaintext, no prefix, no recoverable value.
- **WHEN** the vault round-trips a value under the platform scope (null tenant id), **THEN** it decrypts
  correctly, and a ciphertext produced for one property record **fails** to decrypt as another record
  (AAD binding proven).
- **WHEN** the integration property column is looked up in the secret registry, **THEN** the location
  resolves as an envelope type owned by the **platform** scope with no tenant parent, and the registry
  structural checks (no duplicates / schema conformance) pass.
- **WHEN** a value is encrypted, decrypted, saved or sent, **THEN** no log line, error message, audit
  detail, delivery record or API response contains the credential value, a fragment, a hash or its length.
- **WHEN** an unregistered location or unsupported scope is used, **THEN** the helper fails loudly instead
  of silently storing a reversible value.
- **WHEN** the verification token digest is registered, **THEN** it is classed as **hashed** (one-way),
  never as envelope-encrypted, and is never reversible.

### C. Derived availability precedence

- **WHEN** no integration row exists, **THEN** availability is `not_configured` and the read returns a
  well-formed not-configured view (HTTP success, not an error).
- **WHEN** a row exists and is enabled with no recorded terminal attempt (or only a `pending` attempt),
  **THEN** availability is `configured_unverified` — never `working`.
- **WHEN** the latest terminal attempt succeeded, **THEN** availability is `working` with the latest
  success time.
- **WHEN** the latest terminal attempt failed, **THEN** availability is `failing` with the latest failure
  time **and the provider-supplied reason surfacing** in the view.
- **WHEN** an integration is disabled but has a past successful attempt, **THEN** availability is
  `not_configured` — the disabled short-circuit wins **before** send history.
- **WHEN** the newest terminal attempt is older than an earlier success but recorded later, **THEN** the
  **latest terminal attempt wins** (ordering by completion time, falling back to creation time).
- **WHEN** a success and a failure share an **equal terminal timestamp**, **THEN** the state reads
  `failing` (conservative tie-break) and never `working`.
- **WHEN** a success follows a failure, **THEN** the state moves to `working` and the prior failure reason
  is cleared.
- **WHEN** attempts exist that were recorded while no integration existed (null integration reference),
  **THEN** they do **not** taint a newly created integration — a fresh integration always starts
  `configured_unverified`.
- **WHEN** the availability resolver is called from the settings surface and from a visitor-facing email
  step in the same deployment state, **THEN** both return the **same** derived fact (one source, two
  surfaces) and the same deployment state never disagrees between surfaces.

### D. Test send

- **WHEN** an operator sends a test to a valid address against a working integration, **THEN** exactly
  **one** outbound message is dispatched through the stub provider, exactly **one** `PlatformEmailDelivery`
  row with consumer `test_send` is written and closed `delivered`, `last_tested_at` advances, availability
  moves to `working` (with the new time), and the response reports success.
- **WHEN** the provider rejects the test send, **THEN** the response reports failure **with the provider
  reason**, one delivery row is `failed`, `last_failure_reason` is stamped, availability reads `failing`,
  and **no** success copy appears anywhere.
- **WHEN** a test is attempted against a not-configured or disabled integration, **THEN** the request is
  refused with the honest unavailable message, **no** send occurs, and **no** `delivered` row is written.
- **WHEN** the operator supplies a malformed recipient address, **THEN** validation rejects it before any
  dispatch and no attempt row is created.
- **WHEN** the test completes, **THEN** the platform settings surface and delivery table refresh without a
  reload.

### E. Provider reuse seam & dispatch boundary

- **WHEN** an integration is configured for each of SMTP, SendGrid and Resend, **THEN** the dispatcher
  selects the corresponding **existing, unchanged** provider class and builds the exact property names the
  provider reads, injecting the integration's sender identity.
- **WHEN** a platform send occurs, **THEN** it is dispatched to exactly **one** recipient and creates
  **no** `NotificationChannel`, **no** `ChannelProperty`, **no** group mapping and **no** `NotificationLog`
  row.
- **WHEN** a platform send occurs, **THEN** it resolves **no** tenant, tenant setting or tenant credential;
  it succeeds when the caller has no tenant/workspace context at all.
- **WHEN** the credential decryption fails, the provider raises, or the family is unknown, **THEN** the
  dispatcher returns a typed outcome (unavailable/failed) and **never raises into the caller**, with no
  silent retry into a false success.
- **WHEN** a send is attempted while no integration is configured, **THEN** an attempt row is recorded with
  a **null** integration reference (support can still answer "did it send?") and it does not affect any
  current integration's availability.
- **WHEN** any dispatch path logs, **THEN** log lines carry only consumer and delivery record id — no
  credential, no message body, no link and no token.

### F. Platform delivery record

- **WHEN** any consumer (`registration_verification`, `password_reset`, `password_changed`, `test_send`)
  completes an attempt, **THEN** exactly **one** row is recorded with consumer, recipient address, sender
  identity, outcome, created and delivered timestamps, and failure reason on failure.
- **WHEN** a delivery row is inspected, **THEN** it contains **no** message body, subject, link, token or
  credential value or fragment.
- **WHEN** a recipient address has **no** platform account (non-enumerable reset), **THEN** the row is
  still recorded with a null account reference — the record's sufficiency never depends on account
  existence.
- **WHEN** the delivery record is read through the API newest-first, filterable by consumer, status and
  date range with paging, **THEN** rows are returned in stable newest-first order, filters and paging
  behave, and no row contains content.
- **WHEN** a delivery row is closed once, **THEN** a second close of the same row is refused/no-op and the
  record is never rewritten from failed into delivered.
- **WHEN** the integration is removed, **THEN** past delivery rows survive with `integration_id` nulled and
  remain listable (evidence outlives configuration).

### G. Permissions, tenant isolation & tenancy parity

- **WHEN** a request without `platform::settings` read/manage reaches any integration route, **THEN** it is
  refused with the standard permission denial and **no** provider family, sender, key name, availability or
  other configuration detail leaks in the body, headers or error text.
- **WHEN** a **tenant administrator** or tenant user attempts to read, save, remove, test-send or list
  deliveries, **THEN** every attempt is refused, nothing reveals the integration exists, and no tenant
  surface lists platform email among its notification channels.
- **WHEN** a platform admin reads or writes the integration from the platform settings surface, **THEN**
  the request resolves the root-tenant context for permission evaluation but the mail path itself never
  reads a tenant channel or credential.
- **WHEN** `multi_tenancy_enabled` is **on** and when it is **off**, **THEN** availability, test send,
  the registration gate, sign-in admission, registration verification and reset mail carriage behave
  identically in both states — including that a closed gate refuses registration and an unverified account
  is refused a session in both.
- **WHEN** any verification-path response (register, resend, confirm) is inspected, **THEN** it carries **no**
  access token, refresh token, session cookie or session artifact: the only path open to an unverified
  account is "no token exists", and this is asserted on every such response, not only the happy path.
- **WHEN** a token for an unverified account is forced into the request by a test double (defense in depth),
  **THEN** a representative tenant/workspace endpoint does not serve workspace data to it — the refusal is
  explicit and discloses nothing — and the primary guarantee (no token is ever minted for an unverified
  account) is asserted separately so the two layers cannot mask each other.
- **WHEN** a tenant's own notification channels are inspected after platform email is configured,
  **THEN** they are unchanged — no platform sender appears, and tenant channel CRUD is unaffected.
- **WHEN** Agent Runtime or Communication Hub is scanned, **THEN** it exposes no platform email endpoint,
  holds no credential, and gains no new trust path.

### H. Route ordering & API surface

- **WHEN** `GET /platform/settings/email-integration` is requested, **THEN** it resolves to the
  integration handler and returns the integration view — **not** a `setting-by-key` 404 or a settings-list
  entry proving `/platform/settings/{key}` swallowed the path.
- **WHEN** the existing `/platform/settings/{key}` routes are exercised, **THEN** they are unchanged and
  the tenancy switch and other settings still read/write normally.
- **WHEN** any integration route is called unauthenticated, **THEN** it is refused at the auth layer.

### I. Registration availability gate & no-session registration

- **WHEN** the integration is configured, enabled and not known-failing and a visitor self-registers,
  **THEN** the account, workspace and immutable root membership commit in **one** transaction, the account
  starts `unverified`, **exactly one** `registration_verification` attempt is recorded, and the response is a
  **verification-required result carrying no access token and no session**; the UI lands on the check-email
  screen and onboarding is not reachable.
- **WHEN** the successful registration response is inspected, **THEN** it contains no access token, refresh
  token, session cookie or equivalent credential — only the starting email status and the verification
  outcome — so an unverified account has no credential to present to any workspace endpoint.
- **WHEN** the integration is **not configured**, a visitor submits self-serve registration, **THEN**
  registration is refused **before any write**: one deployment-level message stating verification email
  cannot be sent and registration cannot proceed, and the database shows **no** new account, tenant,
  membership or verification request.
- **WHEN** the integration is **disabled**, registration is likewise refused before any write with the same
  single message, and no row is created.
- **WHEN** the integration is **derivably failing** (latest terminal attempt failed), registration is
  refused before any write with the same message, and no row is created.
- **WHEN** two different visitors attempt registration on the same unavailable deployment, **THEN** both get
  the same status, the same message and the same next step — no per-address or per-typed-input variation.
- **WHEN** the visitor-facing registration availability read is called in each of the four availability
  states, **THEN** it reports the same derived fact the platform settings surface shows (open for `working`
  and `configured_unverified`; closed for `not_configured` and `failing`), so the operator view and the
  visitor view can never disagree.
- **WHEN** the account commits but the post-commit verification send fails (provider error), **THEN** the
  account still exists with its tenant and membership and stays `unverified`, the response reports honestly
  that the message could **not** be sent (never "sent"), one attempt is recorded `failed`, a resend action is
  offered, and **no** session is returned.
- **WHEN** the post-commit send fails and the operator later restores email, **THEN** the resend from the
  check-email screen or the sign-in refusal delivers and the account can be verified without recreating it.
- **WHEN** the registration transaction itself rolls back, **THEN** no verification request, attempt row or
  partial account/tenant survives.
- **WHEN** the registration outcomes (`sent` / post-commit `failed`) are compared, **THEN** they are
  distinguishable in copy but **all** return the same "no session" shape; no outcome implies an authenticated
  result.

### J. Sign-in admission gate

- **WHEN** the **correct** password is submitted for an `unverified` platform account, **THEN** sign-in is
  refused with the distinct `email_not_verified` outcome that explains what to do and offers a resend;
  **no** token is minted, the response carries no session and no workspace data, and no tenant/workspace
  endpoint becomes reachable.
- **WHEN** an **incorrect** password is submitted for any account, **THEN** the failure stays generic and
  carries no verification detail, no `email_not_verified` marker and no resend affordance — the gate must not
  widen the authentication oracle or reveal address existence.
- **WHEN** the correct password is submitted for a `verified` account, **THEN** sign-in succeeds with a
  normal session and the usual workspace capabilities, indistinguishable from today for a verified user.
- **WHEN** the account is verified after an earlier `email_not_verified` refusal, **THEN** the next sign-in
  succeeds — the refusal is not cached and no stale gate persists across the verification.
- **WHEN** a federated (OIDC) account signs in, **THEN** it is unaffected by the gate: no email-status check,
  no `email_not_verified` refusal, and no platform verification mail.
- **WHEN** a resend is requested from the sign-in refusal, **THEN** it is the same throttled, neutral resend
  as elsewhere: the response is identical regardless of account state, no second account or workspace is
  created, and no session is issued.
- **WHEN** the `email_not_verified` refusal is inspected end to end (body, headers, cookies, local/session
  storage), **THEN** it contains no token, no partial workspace payload and no tenant identifier detail.

### K. Verification token lifecycle

- **WHEN** a verification request is issued, **THEN** only a keyed one-way digest is stored (no raw token
  column, no raw token in any log or record), the digest is unique, and the raw token appears only in the
  outbound link.
- **WHEN** the same raw token is digested twice, **THEN** the digests match; different tokens digest
  differently; the digest key is purpose-derived and distinct from the reset-token purpose.
- **WHEN** a token is redeemed with a valid request, **THEN** the request transitions `pending → used` once
  **and** the account becomes `verified` with `email_verified_at` stamped **in one transaction** — neither
  half can commit alone (no consumed-but-unverified, no verified-with-a-live-pending-request).
- **WHEN** the redemption transaction fails partway, **THEN** both the request status and the account status
  roll back together and the token remains redeemable.
- **WHEN** a valid redemption completes, **THEN** **no session or token is issued**; the response is a
  verification result that the UI renders as "you can now sign in", and the user must sign in to obtain a
  session. Admission is proven by a subsequent successful sign-in, not by the confirmation call.
- **WHEN** two redemptions of the same token race, **THEN** exactly one succeeds and the other is refused
  as already used (conditional write; no double-verify).
- **WHEN** a token is presented just inside and just after the 24-hour expiry boundary, **THEN** the
  just-inside token succeeds and the just-after token is refused with an `expired` reason and a route to
  request a new link.
- **WHEN** a newcomer request is issued for the same account and address, **THEN** all prior `pending`
  requests become `superseded` and at most **one** request is redeemable; the older link is refused with
  its distinct reason.
- **WHEN** an unknown/garbage token is presented, **THEN** it is refused as unknown without disclosing
  whether any request ever existed.
- **WHEN** a link for an already-verified account is opened again, **THEN** the response reports
  "already verified" with **no** further write, no additional audit completion event and **no** session —
  repetition never re-admits.
- **WHEN** a resend is requested inside the throttle interval or beyond the rolling-window cap, **THEN** a
  retry hint is returned, **nothing is sent**, no new redeemable request is created, and the account stays
  in its current state.
- **WHEN** a resend is permitted, **THEN** it supersedes the previous request and attempts delivery,
  returning an honest outcome (never a bare success), and it **never creates a second account or workspace
  and never invalidates the existing one**.
- **WHEN** a federated (OIDC) account is queried or asked to verify, **THEN** status resolves as
  provider-owned, no verification mail is produced, and no request row is created.
- **WHEN** verification status is requested, **THEN** it reports the status, live-request flag and retry
  hint only — never request history, and never an address-existence signal.
- **WHEN** `POST /auth/verification/confirm` is called with only a token, **THEN** it works **without** a
  session, without an `X-Tenant` header, and without workspace context (public allowlist + tenant-bypass),
  while `status`/`request` still require authentication.
- **WHEN** accounts existing before rollout are read after migration, **THEN** they are `verified` with
  `email_verified_at` set (grandfathered) and **can sign in** — the gate never retroactively locks out a
  pre-existing account; federated accounts resolve provider-owned.
- **WHEN** a new registration is created after rollout, **THEN** it defaults to `unverified` (the model
  default and the explicit construction agree) while every grandfathered row stays `verified`.

### L. Verification result page & frontend verification states

- **WHEN** a registration succeeds, **THEN** the sign-up page navigates to the **check-email** screen (never
  onboarding or the workspace), no access token or session is written to memory, local storage, session
  storage or cookies, and the check-email screen offers a resend action.
- **WHEN** registration is unavailable (not configured, disabled or failing), **THEN** the sign-up form is
  rendered unavailable with one deployment-level message for every visitor, the submit path is not offered,
  and no success screen appears.
- **WHEN** the post-commit verification send failed, **THEN** the check-email screen states honestly that the
  message could not be sent and that the account is not yet active, with the resend action and no claim of
  a send.
- **WHEN** the confirmation link is opened and the token is valid, **THEN** the success panel renders, the
  verification status cache flips immediately without a reload, the copy tells the user they can now sign in,
  and the panel directs to the sign-in page — it does **not** sign the user in.
- **WHEN** the token is expired, **THEN** the expired panel renders with a route to request a new link.
- **WHEN** the token was already used or superseded, **THEN** the already-used/superseded panel renders with
  a route forward (sign in or request a new link) and no further effect.
- **WHEN** the link carries no token, **THEN** an explicit unusable panel renders instead of an error
  page, and the token is never written to local or session storage.
- **WHEN** the sign-in page receives an `email_not_verified` refusal, **THEN** it renders the actionable
  blocked-sign-in message with a resend action, keeps the user on the sign-in page, and stores no session.
- **WHEN** an unverified account somehow reaches a workspace or account-settings surface, **THEN** no
  dismissible unverified prompt is rendered because the surface is not reachable; the test asserts the gate
  (redirect to check-email/sign-in) rather than any advisory banner.
- **WHEN** email is unavailable when a resend is attempted, **THEN** the resend path shows the honest
  unavailable message and never claims a send; a throttled resend shows "try again later" with the retry
  hint and sends nothing.
- **WHEN** the account is verified and the user signs in, **THEN** no verification banner, badge or prompt
  appears anywhere in the shell, and no leftover advisory state re-renders.
- **WHEN** a federated or super-admin session renders the shell, **THEN** no verification surfaces appear at
  all (there is no verification entry to gate on the `platform_account` claim marker).

### M. Reset / password-changed mail carriage (predecessor boundary)

- **WHEN** a reset is requested for a platform-issued address with the integration working, **THEN**
  exactly one `password_reset` delivery row is recorded `delivered`, the reset mail is dispatched through
  the platform dispatcher, and **no** tenant notification channel is read.
- **WHEN** a reset is completed on an account that is still `unverified`, **THEN** the credential is
  replaced and sessions are invalidated as before, but `email_status` is **not** written, sign-in **stays
  blocked** with `email_not_verified`, and the reset completion surface says so plainly and offers
  verify/resend.
- **WHEN** the reset completion surface is inspected for an unverified account, **THEN** it does not
  auto-sign-in, does not issue a session and points the user to verification and resend.
- **WHEN** a reset is requested while the integration is not configured or failing, **THEN** the
  response is still the **identical neutral confirmation**, the entry point carries the same
  deployment-level "reset email is currently unavailable" message for **all** visitors, no "sent" claim
  appears, and the account/workspace state is untouched.
- **WHEN** a reset is requested for an address that matches **no** account, **THEN** the confirmation,
  timing and next step are identical to the matching-address case and no account is created.
- **WHEN** the reset capability probe is called, **THEN** it reports deployment-level availability sourced
  from the platform resolver (not a designated channel) with no per-address behaviour, in every one of the
  four availability states.
- **WHEN** a password change succeeds and the password-changed notice is sent, **THEN** exactly one
  `password_changed` delivery row is recorded, the notice contains no link or credential, and the change
  itself succeeds regardless of delivery outcome.
- **WHEN** the password-changed notice delivery fails, **THEN** the change still completes, the response
  reports the true delivery outcome (delivered vs unavailable/failed) without downgrading the change, and
  no false "notice sent" claim appears.
- **WHEN** the predecessor's reset/change suites run unchanged, **THEN** token lifetime, single use,
  throttling, password rules and `credential_version` session invalidation all still pass with no
  behavioural change.

### N. Audit

- **WHEN** the integration is created, updated, tested, disabled or removed, **THEN** the matching audit
  event is written with actor, time, outcome and derived availability before/after, attributed to the root
  tenant and marked security-relevant.
- **WHEN** a verification is requested or completed, **THEN** the corresponding audit event is written,
  and completion is recorded only on a real `pending → used` transition (not on an already-verified or
  refused redemption).
- **WHEN** any audit detail is inspected (including the test-send event), **THEN** it contains only key
  **names**, provider family, sender address, recipient and outcome — **no** credential value, fragment,
  length or hash.
- **WHEN** an ordinary lifecycle send (not a test) is inspected, **THEN** its evidence lives in the
  delivery record, and only the operator test send is additionally audited.

### O. i18n & presentation

- **WHEN** every new surface (integration card/dialogs, delivery table, check-email screen,
  registration-unavailable state, blocked sign-in refusal, verification result panels,
  reset-completed-still-unverified surface, availability notice, sign-in note) is scanned for hardcoded copy,
  **THEN** all user-facing text resolves through `t()` and its key exists in the English locale file.
- **WHEN** a locale key is missing at runtime, **THEN** the test detects it (no raw key rendered as visible
  copy in the shipped surfaces).
- **WHEN** the four availability states, the check-email variants (sent / could-not-send), the
  registration-unavailable state, the `email_not_verified` refusal, the verification result states
  (success / expired / used / superseded / missing token) and the removed/disabled variants are rendered,
  **THEN** each shows distinct, honest copy and the correct action set — no state reuses "configured as
  working" wording and no state claims a send or a verification that did not happen.
- **WHEN** any verification or registration surface is inspected, **THEN** no copy suggests an unverified
  account can proceed, dismiss a prompt, or "continue anyway" to the workspace.

---

## Edge Cases & Risks

- **Singleton race** — two concurrent first saves must not create two integration rows; assert the unique
  singleton constraint rejects the loser and the service still converges on one row.
- **Secret registry registration** — a missing/duplicated location entry makes encryption fail at runtime
  (or, worse, store plaintext); the registry structural test and the round-trip test must both gate this.
- **Migration backfill** — a failed grandfathering backfill either nags every existing user or violates the
  non-null `email_status`; assert against real pre-existing rows, not fixtures.
- **Route shadowing** — registering the email-integration router after the generic settings router returns
  a setting 404; a dedicated read test is the only guard, keep it.
- **Email-down degradation** — a refactor that lets the dispatcher raise, or a caller that pre-asserts
  success, produces a 500 on registration or a false "sent"; test every failure mode through the caller.
- **Stale cached status** — the tech-spec forbids an availability cache; if one is introduced, a
  cross-worker stale `working` misleads visitors. Assert availability is read fresh after a failed send.
- **Provider timeout / exception not raising into caller** — a hanging or throwing provider must still
  close the delivery row and return a typed outcome; test with a provider stub that raises and one that
  times out, and assert no partial or double row.
- **Property reconciliation wiping secrets** — a "replace row set" bug that deletes an omitted secret
  silently disables mail; the preserve-on-omit test is mandatory.
- **Token replay / concurrency** — non-conditional consumption allows double verification; assert the
  conditional `pending → used` write under a racing pair and after supersede.
- **Enumeration & timing** — the reset confirmation and verification status must not differ in wording,
  timing branch or payload for known vs unknown addresses/requests; any per-address branch is a defect.
- **Availability tie-break regression** — a naive "latest row by id" picks the success on an equal
  timestamp and over-reports health; keep the explicit equal-timestamp failure test.
- **Frontend React Query cache** — a mutation that does not invalidate the integration key leaves a stale
  card behind the closed dialog, and a confirm that does not update the verification key leaves the result
  page disagreeing with the account; every mutation test asserts the refetch/update, with no reliance on a
  page reload.
- **Secret leakage via error text** — provider exceptions can embed the API key in the message; the
  failure-reason redaction must be asserted on the recorded `error` and the returned reason.
- **Tenant-visible leakage** — listing channels or settings from a tenant must not surface the platform
  integration; a cross-surface sweep test guards against accidental inclusion.
- **Unverified treated as advisory (defect)** — any code path that signs in an unverified account, mints a
  token on registration/resend/confirm, or exposes a dismissible "continue anyway" prompt is a
  product-defect regression; assert the gate on sign-in and on one representative workspace endpoint.
- **Token minted on a verification path** — the highest-value regression: a registration or confirm
  response that carries an access token hands an unverified account a workspace. Assert the absence of any
  token/session artifact on every such response, not only the failure branches.
- **Gate and availability drift** — the registration gate reading a different availability fact than the
  operator card lets sign-up open while settings says failing (or vice versa); both must call the same
  resolver, asserted with one deployment state read from both surfaces.
- **Oracle widening at sign-in** — returning `email_not_verified` for a wrong password, or only for existing
  addresses in a distinguishable way, turns the gate into an account-enumeration oracle; assert the wrong
  password stays generic and the refusal reveals no workspace/tenant detail.
- **Reset laundering the gate** — a reset completion path that also writes `email_status` would admit an
  unverified account; assert reset on unverified leaves sign-in blocked.

---

## Acceptance Criteria Checklist

Maps to `prd.md` acceptance criteria (plus the grandfathering constraint that governs rollout). Not
pre-checked.

**Platform email integration management**
- [ ] A platform admin can configure exactly one integration, choosing an already-supported family (SMTP
      relay, SendGrid or Resend) and the sender identity it sends from.
- [ ] Saving requires a sender address and the provider's required settings; missing/invalid input is
      rejected with a specific, actionable message and no half-configured state is saved.
- [ ] On save the integration appears showing provider family, sender address, a credential **configured**
      indicator and its current availability status.
- [ ] Reopening pre-populates every non-secret setting; the credential field is blank and marked
      configured, and saving without re-entering it preserves the stored credential.
- [ ] Replacing a credential succeeds and the new value is never echoed back — not in the form, a
      confirmation, a response or an audit entry.
- [ ] A test message to an operator-chosen address is sent with a plain sent/failed answer and the
      provider's reason on failure; the result updates status and last-test time.
- [ ] The admin can disable or remove after explicit confirmation; afterwards it shows **not configured**,
      email steps say so honestly, and a new integration can be configured from scratch.
- [ ] After saving, testing, disabling or removing from the dialog, platform settings reflects the new
      state without a manual reload.
- [ ] Tenant admins and tenant users cannot see or change platform email settings; any attempt is refused
      with a clear permission message and reveals nothing about the configuration.
- [ ] Every configuration change, test send, disable and removal is recorded with actor, time and outcome,
      and no record contains a credential value, fragment or length.

**Honest availability reporting**
- [ ] The integration reports one of four actionable states: not configured, configured but not yet
      verified, working (with last success time), failing (with failure time and reason).
- [ ] "Configured" is never presented as "working": working only after a successful send; a failure moves
      it to failing until a later send succeeds.
- [ ] Every send attempt (verification, reset, password-changed, test) is recorded once with consumer,
      recipient, outcome, timestamp and failure reason; never a credential, body, link or token.
- [ ] The product never claims an email was sent unless the attempt succeeded, and never claims an address
      is verified unless verification happened.
- [ ] When not configured, every email-dependent step shows the same message for every visitor, with no
      address-specific behaviour.
- [ ] When failing, only email-dependent steps degrade, visibly, and there is no silent retry into a false
      success.
- [ ] The integration is available wherever platform settings are reachable, independently of the tenancy
      switch — platform mail works the same with multi-tenancy on or off.

**Email verification at self-serve registration**
- [ ] A self-registering visitor creates the account, workspace and root membership, but **no authenticated
      session is issued**: the account starts **unverified**, the visitor is directed to check their email,
      and the workspace cannot be used until the address is confirmed.
- [ ] **Unverified blocks sign-in**: a platform-issued account cannot sign in until verified and no
      workspace capability is available; the correct password is refused with an `email_not_verified`
      message that explains what to do and offers a resend, while still withholding all workspace access.
- [ ] A wrong password remains a generic failure with no verification detail, so the gate does not become an
      existence oracle.
- [ ] Self-serve registration is offered only when the integration is configured and enabled; when it is not
      configured, disabled or known to be failing, the form is unavailable with **one** honest message for
      every visitor and **no account or workspace is created**.
- [ ] A post-commit verification send failure is reported honestly (never as "sent"), the account stays
      unverified, and a resend action is offered on both the confirmation screen and the sign-in refusal.
- [ ] Resending a verification message is throttled, and a too-frequent request sees a "try again later"
      message naming what to do next.
- [ ] The verification link works once; opening it after use, after a newer message, or after expiry is
      refused with a clear explanation and a route to request a new one.
- [ ] Successful verification changes the account status immediately and enables sign-in; the result page
      tells the user they can now sign in (and performs no sign-in itself); reopening the link reports
      already verified with no further effect.
- [ ] Verification is bound to the address registered at the time: repeated requests never create a second
      account or workspace and never invalidate the existing one.
- [ ] The verification message contains only what is needed to complete verification and exposes no
      workspace, membership or other account detail.
- [ ] Identity-provider users are not sent platform verification mail and are told their credentials and
      address are managed by their provider; their sign-in is unaffected by the gate.
- [ ] Accounts that already exist when verification ships are grandfathered as **verified** and can sign in;
      only new self-serve registrations start **unverified**.

**Password-reset delivery (platform-issued accounts)**
- [ ] A reset request for a platform-issued account is delivered through the platform integration, from
      the sign-in entry point before any workspace is selected, for an account in no workspace or several.
- [ ] No tenant notification channel is consulted for reset mail; a workspace with no email configured
      can neither block nor receive platform reset mail.
- [ ] The confirmation after requesting a reset is identical whether or not the address matches a platform
      account — same wording, timing and next step.
- [ ] Because the confirmation cannot vary per address, unavailability is a deployment-level fact shown to
      every visitor; the entry point carries the same honest "reset email is currently unavailable" message
      and never claims a reset email was sent.
- [ ] Each reset request that reaches the platform integration is recorded as an attempt with recipient,
      outcome and failure reason, so "did it send, and why not?" is answerable for that address.
- [ ] A password reset never bypasses verification: completing a reset on an unverified account leaves
      sign-in blocked until the address is verified, and the completion surface says so and offers a resend.
- [ ] The password-changed notice is also delivered through the platform integration and degrades honestly
      when unavailable, never blocking the password change itself.
- [ ] This epic changes only how reset and password-changed mail is carried; the reset/change flows
      (link lifetime, single use, throttling, password rules, session invalidation) remain as specified by
      `platform-user-password-reset`.

**Credential protection for the integration**
- [ ] The credential is protected at rest so a copy of the platform database alone cannot reveal it, and it
      is used only by the platform's own mail service at send time — never by agents, tenant services or
      clients.
- [ ] No response, screen, export, notification, log, error message, audit entry or monitoring record ever
      contains a credential value.
- [ ] The integration is platform-scoped, not tenant-scoped: not listed among any tenant's channels, not
      routed by a tenant, not adopted by or exported to a tenant.
- [ ] A platform email credential is protected to the same standard as tenant credentials; a copy of the
      database alone reveals nothing usable.

---

## Test File References

Paths follow `easyspec-config.yaml` `source.tests` (`backend/tests/`, `frontend/src/__tests__/`,
`e2e/tests/`). All backend integration tests run against a real database session (SQLite app-data
harness for the request-scoped services; PostgreSQL for schema/migration constraints); every
automated layer stubs the provider boundary so no real email leaves the machine.

### Backend — unit / service

- `backend/tests/core/test_platform_email_secrets.py` — platform-scope round trip, null-tenant
  context, AAD cross-record rejection, loud unregistered/hashed-location failure, no secret logging.
- `backend/tests/core/test_secret_registry.py` (extended) — platform-scope envelope location,
  null-tenant context, no duplicates, only the property value is protected, digest not envelope.
- `backend/tests/services/test_platform_email_integration_service.py` — per-family validation,
  unknown keys/family, first-save credential requirement, preserve-on-omit/replace, health reset on
  identity change (not on port edits), singleton upsert, property reconciliation, disable, removal
  retaining delivery rows, audit without credential material.
- `backend/tests/services/test_platform_email_availability.py` — all four states, disabled
  short-circuit over a past success, latest-terminal-wins ordering, equal-timestamp failure
  tie-break, pending-only unverified, null-integration attempts not tainting a new integration,
  success clearing the prior reason, settings/visitor resolver agreement, registration predicate.
- `backend/tests/services/test_platform_mail_dispatcher.py` — family→existing provider class,
  property-name adaptation with injected sender, one send/one recipient/one delivery row, no tenant
  notification rows, provider rejection/exception/decrypt failure/unsupported family typed outcomes,
  null-integration unconfigured attempts, disabled/invalid-recipient paths, log redaction.
- `backend/tests/services/test_email_verification_service.py` — digest determinism and purpose
  separation, supersede, 24h expiry boundary, single-use/consumed/already-verified, superseded,
  unknown, transactional rollback leaving the token redeemable, resend throttle interval and window
  cap, neutral identical resend, unavailable deployment, federated provider-owned, status facts.
- `backend/tests/services/test_platform_account_mail_path.py` — reset and password-changed attempts
  recorded with their consumers, outbound link only in the message (no record), no tenant channel
  lookup, capability probe maps every availability state, delivery failure never raises and never
  writes verification state.
- `backend/tests/services/platform_email_helpers.py` — shared fixtures (not a test module).

### Backend — API / security (real DB session)

- `backend/tests/api/v1/test_platform_email_integration_api.py` — read view, route ordering,
  save/read/disable/remove, validation writes nothing, test-send success/failure/invalid/not
  configured, delivery filters/paging/newest-first and metadata-only shape, permission denial leak
  sweep.
- `backend/tests/api/v1/test_registration_gate.py` — open gate creates an unverified account with no
  token and sends exactly once; post-commit failure honest; not configured/disabled/failing/removed
  refuse before any write; public probe parity.
- `backend/tests/api/v1/test_signin_admission_gate.py` — `email_not_verified` with no token,
  repeated refusals, wrong-password/unknown/federated generic failure, verified sign-in, confirm
  unlocks sign-in and issues no session, repeat confirm reports already verified.
- `backend/tests/api/v1/test_email_verification_api.py` — status auth boundary, public
  resend/confirm, status live facts/provider-owned, neutral identical resend, throttle, distinct
  refusal panels, no second account/request, no session.
- `backend/tests/api/v1/platform_email_api_helpers.py` — shared app/test-client helpers (not a test
  module).
- `backend/tests/security/test_platform_email_permissions.py` — tenant admin/user denied via the
  real permission engine with no configuration detail, root platform admin allowed, routes live
  only under `/platform/settings/email-integration`, no tenant channel created.
- `backend/tests/test_tenant_registration.py` (updated) — token-free registration contract, gate
  required for open registration, unverified start, verified sign-in, tenancy-off admission.

### Backend — schema / migration (real PostgreSQL)

- `backend/tests/db/test_platform_email_schema.py` — four tables and account columns/nullability,
  all new enum members, singleton/duplicate-property/unique-digest constraints, cascade + delivery
  `integration_id` nulling, `unverified` default, grandfathering backfill on a scratch database,
  no content/credential columns and no stored status, gated downgrade/upgrade round trip.

### Frontend — component (Vitest)

- `frontend/src/__tests__/EmailIntegrationCard.test.tsx` — four availability states, configured chip,
  action sets, no credential input.
- `frontend/src/__tests__/EmailIntegrationDialog.test.tsx` — populate/preserve/replace, first-save
  credential, client validation, server field errors, dialog error standard.
- `frontend/src/__tests__/TestSendDialog.test.tsx` — success/failure outcomes, no success copy on
  failure, refusal when not configured, dialog error.
- `frontend/src/__tests__/RemoveIntegrationDialog.test.tsx` — disable vs remove acknowledgement,
  no action without acknowledgement, dialog error.
- `frontend/src/__tests__/PlatformDeliveryRecordTable.test.tsx` — rows, filters/paging defaults,
  empty states, no content fields.
- `frontend/src/__tests__/PlatformEmailAvailabilityNotice.test.tsx` — one message per deployment
  state, registration context, healthy hidden unless requested, identical copy.
- `frontend/src/__tests__/CheckEmailPage.test.tsx` — honest outcomes, resend neutral/throttled/error,
  address and no token storage.
- `frontend/src/__tests__/VerifyEmailPage.test.tsx` — success/already-verified/expired/consumed/
  superseded/unknown/missing token, no storage, no sign-in, retry.
- `frontend/src/__tests__/SignUpPage.verification-gate.test.tsx` — closed probe and 503 refusal,
  post-commit failure routed honestly to check-email with no token.
- `frontend/src/__tests__/LoginPage.emailNotVerified.test.tsx` — distinct refusal, resend, no
  session; wrong password generic with no verification detail.
- `frontend/src/__tests__/AccountSettingsPage.test.tsx` — verified badge/time, provider-owned, no
  dismissible unverified prompt or “continue anyway”.
- `frontend/src/__tests__/PlatformSettingsPage.test.tsx` (extended) — integration card + delivery
  table alongside the tenancy switch with the email API mocked.
- `frontend/src/__tests__/SignUpPage.test.tsx` (updated) — routes to check-email, stores no token,
  never onboarding.

### E2E — Playwright

- `e2e/tests/platform-email.spec.ts` — mocked operator path (configure, client validation, test send
  success/failure, disable, remove, derived failing state) and visitor path (registration
  unavailable, register → check-email with no token, blocked sign-in + resend with generic
  wrong-password, valid link → sign in).
- `e2e/tests/platform-email.real-backend.spec.ts` — **`Real Backend Integration - platform email`**:
  real API + migrated PostgreSQL + a local SMTP capture sink (no real mail): save an integration,
  real test send, real registration with no session, `email_not_verified` refusal, capture and
  confirm the token (no session), sign in, delivery-record/DB assertions, removal keeps evidence.
