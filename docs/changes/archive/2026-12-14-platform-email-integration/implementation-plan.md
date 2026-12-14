# Implementation Plan: platform-email-integration

## Overview

Builds a singleton, platform-scoped email sender in Control Center — its own entity, its own platform-scope credential envelope, a derived four-state availability, a platform-scoped delivery record and a test send — then reuses the existing SMTP/SendGrid/Resend providers through a new dispatch seam that needs no tenant channel row. It then makes email verification a **hard admission gate**: self-serve registration is refused before any write when the integration cannot send, a successful registration creates the account, workspace and root membership but issues **no session**, sign-in refuses an unverified platform account with a distinct resend-bearing outcome, and confirmation admits the account without issuing a session. The same sender carries the password-reset / password-changed mail owned by `platform-user-password-reset` (which never verifies), surfacing results in platform settings, the check-email screen, the verification result page and the sign-in entry point.

## Task Checklist

### Phase 1 — Data model and migration

- [x] 1.1 — Add the singleton `PlatformEmailIntegration` model and provider-family enum
- [x] 1.2 — Add the `PlatformEmailIntegrationProperty` model
- [x] 1.3 — Add the `PlatformEmailDelivery` record with consumer and status enums
- [x] 1.4 — Add the `EmailVerificationRequest` model with status and source enums
- [x] 1.5 — Add `email_status` and `email_verified_at` to the platform account
- [x] 1.6 — Extend the audit event vocabulary with the platform email events
- [x] 1.7 — Export the new models from the models package
- [x] 1.8 — Register the integration property secret as a platform-scope envelope location
- [x] 1.9 — Generate, review and apply the Alembic migration

### Phase 2 — Integration service, credential handling and availability

- [x] 2.1 — Add the platform email integration repository
- [x] 2.2 — Add platform-scope property encryption and decryption helpers
- [x] 2.3 — Define per-provider required settings and validation
- [x] 2.4 — Implement save/update/disable with property reconciliation and credential preservation
- [x] 2.5 — Implement removal and the integration lifecycle audit events
- [x] 2.6 — Assemble the integration view with configured indicators only
- [x] 2.7 — Implement the derived availability resolver

### Phase 3 — Platform mail dispatch seam and delivery records

- [x] 3.1 — Add the platform delivery service (open and close one attempt)
- [x] 3.2 — Stamp integration health facts from completed attempts
- [x] 3.3 — Add provider selection and the property adapter
- [x] 3.4 — Implement `PlatformMailDispatcher.send` with a typed outcome
- [x] 3.5 — Map unavailable and failed paths without raising into callers
- [x] 3.6 — Add the delivery record query with filters and paging

### Phase 4 — Platform settings API

- [x] 4.1 — Add the route group, schemas and registration ordering
- [x] 4.2 — Implement the integration read endpoint
- [x] 4.3 — Implement the save/disable endpoint
- [x] 4.4 — Implement the remove endpoint
- [x] 4.5 — Implement the test-send endpoint
- [x] 4.6 — Implement the delivery-record endpoint

### Phase 5 — Verification service and public confirmation

- [x] 5.1 — Implement token generation and the keyed digest helper
- [x] 5.2 — Implement issue/supersede with the 24-hour lifetime
- [x] 5.3 — Implement single-use consumption with distinct refusal reasons
- [x] 5.4 — Implement public resend throttling and status reporting
- [x] 5.5 — Add the verification route group and public path allowlists

### Phase 6 — Registration integration and admission gate

- [x] 6.1 — Add the derived registration availability predicate and typed refusal
- [x] 6.2 — Expose the public registration availability probe and enforce the gate before any write
- [x] 6.3 — Create self-serve accounts with unverified email status and no session
- [x] 6.4 — Issue and attempt verification after the registration commit
- [x] 6.5 — Return the verification-required result without a token
- [x] 6.6 — Enforce the sign-in admission gate in the platform password path

### Phase 7 — Password-reset and password-changed mail path

- [x] 7.1 — Carry reset-link mail through the platform dispatcher
- [x] 7.2 — Carry the password-changed notice through the platform dispatcher
- [x] 7.3 — Re-point reset-mail availability to the platform resolver
- [x] 7.4 — Keep password reset from verifying and report the block on completion

### Phase 8 — Frontend platform settings UI

- [x] 8.1 — Add the platform email API client module
- [x] 8.2 — Build the email integration card
- [x] 8.3 — Build the integration edit dialog
- [x] 8.4 — Build the test-send dialog
- [x] 8.5 — Build the disable and remove confirmations
- [x] 8.6 — Add the delivery record table and wire everything into platform settings

### Phase 9 — Frontend verification UI and i18n

- [x] 9.1 — Add the verification API client module
- [x] 9.2 — Add the shared verification resend hook and throttle state
- [x] 9.3 — Build the check-email screen and route sign-up to it
- [x] 9.4 — Build the verification result page and its public route
- [x] 9.5 — Add the email-not-verified refusal and resend to the sign-in page
- [x] 9.6 — Build the verified-only account settings page and finish routes and i18n

### Phase 10 — Forgot-password and password-changed UI integration

- [x] 10.1 — Build the shared deployment-level availability notice
- [x] 10.2 — Integrate the availability notice into the reset entry point
- [x] 10.3 — Report the password-changed delivery outcome honestly
- [x] 10.4 — Add reset-mail availability to the sign-in page
- [x] 10.5 — State the verification requirement on the reset completion surface

### Phase 11 — Tests

- [x] 11.1 — Backend tests for the secret registry entry and platform-scope crypto
- [x] 11.2 — Backend tests for validation, credential preservation and availability precedence
- [x] 11.3 — Backend tests for the dispatch seam and delivery recording
- [x] 11.4 — Backend API tests for the integration routes and permissions
- [x] 11.5 — Backend tests for verification tokens, registration and non-enumerability
- [x] 11.6 — Backend tests for reset/change mail carriage and the capability probe
- [x] 11.7 — Backend migration and schema-constraint tests
- [x] 11.8 — Frontend tests for every new surface and state
- [x] 11.9 — End-to-end test of configure → test send → register → verify → sign in

### Phase 12 — Documentation and master updates

- [ ] 12.1 — Apply the master product spec updates
- [ ] 12.2 — Apply the master architecture updates and create the platform email module page
- [ ] 12.3 — Apply the master data-model updates
- [ ] 12.4 — Apply the master technology, QA and operations references
- [ ] 12.5 — Run the final consistency pass over change docs, master docs and code

---

## Phase 1 — Data model and migration

### 1.1 — Add the singleton `PlatformEmailIntegration` model and provider-family enum

Create `backend/app/db/models/platform_email_integration.py`. Define the provider-family enum (`smtp`, `sendgrid`, `resend`), a module-level constant holding the fixed singleton sentinel value, and an entity with: the singleton key (unique), provider family, sender address, optional sender name, the operator `enabled` switch, last-tested / last-success / last-failure timestamps, a last-failure reason string, the last-updating platform user reference, and created/updated timestamps. Follow the house declarative style used by the tenancy models (UUID primary key, timezone-aware timestamps, server defaults). Add a uniqueness constraint on the singleton key and an index on the provider family only if a query needs it. The docstring must state that availability is derived and that there is no status column.

**Done when**: the model imports cleanly, the enum is a typed Python enum, no `status` column exists, and the unique singleton constraint is declared.

### 1.2 — Add the `PlatformEmailIntegrationProperty` model

In the same module, add the per-key property entity: integration reference with cascade delete, key, encrypted value, `is_secret` disclosure flag, created/updated timestamps, and a unique constraint on `(integration, key)`. Mirror the shape of the tenant `ChannelProperty` but carry no tenant reference. The docstring must record that every value is protected at rest and that `is_secret` governs disclosure only.

**Done when**: the model imports cleanly, the unique per-key constraint exists, cascade delete from the integration is declared, and there is no tenant column.

### 1.3 — Add the `PlatformEmailDelivery` record with consumer and status enums

Create `backend/app/db/models/platform_email_delivery.py`. Define the closed consumer vocabulary (`registration_verification`, `password_reset`, `password_changed`, `test_send`) and the attempt status (`pending`, `delivered`, `failed`) in this module — do not extend the tenant notification enums. Fields: a nullable historical integration reference that is cleared to null (not cascaded away) when the integration is removed, consumer, recipient address, sender address at send time, status, failure reason, nullable account reference, nullable correlation reference, created and delivered timestamps. Add indexes for the newest-first read by consumer/status/date.

**Done when**: the model imports cleanly, the integration reference is nullable and clears without deleting the delivery row, and no body, subject, link, token or credential column exists.

### 1.4 — Add the `EmailVerificationRequest` model with status and source enums

Create `backend/app/db/models/email_verification_request.py`. Define the status enum (`pending`, `used`, `expired`, `superseded`, `revoked`) and source enum (`registration`, `resend`, `operator_assisted`). Fields: account reference (cascade on account delete is acceptable only if audit value is preserved elsewhere — otherwise restrict), the address copied at issue time, the unique keyed token digest, status, source, expiry, created and consumed timestamps. Index the digest lookup and the per-account pending lookup. No raw-token column.

**Done when**: the model imports cleanly, the digest column is unique, and a static check finds no plaintext-token column.

### 1.5 — Add `email_status` and `email_verified_at` to the platform account

Extend `backend/app/db/models/platform_user.py` with an `EmailStatus` enum (`unverified`, `verified`) and a non-null `email_status` defaulting to `unverified`, plus a nullable `email_verified_at`. Do not add a stored federated flag: federated-ness stays derived from the absence of `password_credential`, as today. The docstring must state that the status is the **sign-in admission gate** for platform-issued accounts — `unverified` blocks sign-in and every workspace capability, and only a redeemed verification request moves it to `verified` — that federated accounts are not gated by it, and that it is not a lifecycle status. Do not add counters or dismissal fields.

**Done when**: existing rows remain valid under the default, and the model exposes exactly the two new fields.

### 1.6 — Extend the audit event vocabulary with the platform email events

Add the seven members to `TenantAuditEventType` in `backend/app/db/models/tenant_audit_event.py`: integration created, updated, tested, disabled, removed, verification requested and verification completed, using the documented lower-snake identifiers. Leave the actor enum unchanged; platform admins use `platform_admin`, the account holder uses `tenant_user`, unresolved system actions use `system`.

**Done when**: all seven members exist, prior members are untouched, and no member name implies a credential.

### 1.7 — Export the new models from the models package

Register every new model and enum in `backend/app/db/models/__init__.py` alongside the tenancy notification models so Alembic autogenerate sees them.

**Done when**: importing `PlatformEmailIntegration`, `PlatformEmailIntegrationProperty`, `PlatformEmailDelivery`, `EmailVerificationRequest` and their enums from `app.db.models` succeeds and autogenerate detects the new tables.

### 1.8 — Register the integration property secret as a platform-scope envelope location

Add a `SecretLocation` entry to `SECRET_LOCATIONS` in `backend/app/core/secret_registry.py` for the property table's encrypted-value column, with the platform scope owner, envelope protection class, and the `<table>.<column>` location key. Add a short comment beside the existing envelope entries noting that this is the platform-scoped family with no tenant parent. Do not add an entry for the verification digest: it is a one-way hash, not an envelope; if the registry's hashed section is extended, register it there with the platform scope owner.

**Done when**: the registry `require()` resolves the new location, `build_secret_context` accepts it with a null tenant id, and the registry structural test's duplicate and schema checks pass.

### 1.9 — Generate, review and apply the Alembic migration

Generate one autogenerated revision through the project's standard workflow, then hand-review it per `AGENTS.md` before applying: the `down_revision` chain is correct; the revision does not recreate, drop or alter-in-place an existing database enum type; the genuinely new database types are created once; the audit event-type enum gains its new members through plain statements rather than parameterized queries; the new tables and the two account columns are present; and the downgrade is reversible. Apply it through the standard upgrade path and confirm the database reports the latest revision as head. The revision **backfills every existing account row to `verified` with `email_verified_at` stamped** (grandfathering accounts that predate the gate so nobody is retroactively locked out of an address supplied before the feature existed), while the column default for new rows stays `unverified`; federated accounts resolve as provider-owned. New self-serve registrations after rollout therefore start `unverified`.

**Done when**: the migration status check reports the new revision as head, a downgrade/re-upgrade round trip succeeds on a scratch database, and existing rows read the enum default.

## Phase 2 — Integration service, credential handling and availability

### 2.1 — Add the platform email integration repository

Create `backend/app/services/email/platform_email_repository.py`. Provide: load the singleton with its properties, upsert the singleton's non-secret facts, delete the integration, list properties, and replace the property row set for one save. The replace method must take the incoming key/value map and a set of secret keys: keys absent from the incoming map are deleted, plain keys are rewritten, and an absent secret key leaves the stored row untouched. No commit inside the repository.

**Done when**: a second upsert updates the same row rather than creating another, deleting the integration removes its properties, and an omitted secret key survives a replace.

### 2.2 — Add platform-scope property encryption and decryption helpers

Create `backend/app/services/email/platform_email_secrets.py`. Wrap the existing vault with two awaitable helpers that build the secret context for the property table/column/record id with a **null tenant id** and call the scoped encrypt/decrypt methods. Both helpers must reject an unregistered location loudly and must never log the plaintext, ciphertext or length. Decryption is the only place a credential becomes readable and must be called from the dispatcher at send time only.

**Done when**: round-tripping a value through the helpers works, and a value encrypted for one property record fails to decrypt as another record (AAD binding proven).

### 2.3 — Define per-provider required settings and validation

Create `backend/app/services/email/platform_email_integration_service.py` with a constant describing, per provider family, the required non-secret keys and the secret key name (SMTP relay host/port/username, sender address, TLS flag, relay password; API key plus sender address and optional sender name for SendGrid and Resend). Validation reuses the existing `is_valid_email`, rejects a missing sender address, rejects a missing or out-of-range SMTP port, rejects unknown provider families and rejects unknown keys. Produce field-level messages suitable for inline display and never echo a credential.

**Done when**: each family's incomplete payload is rejected with a specific message, a valid payload for each family passes, and an unknown key is rejected.

### 2.4 — Implement save/update/disable with property reconciliation and credential preservation

Add the integration service method that: loads the singleton, validates the payload, preserves the stored credential when the request omits it (and requires one on first configuration), replaces the property row set, sets `enabled` from the request, resets the health facts only when the provider family or sender changes (a sender/credential replacement must not inherit `working`), and returns the refreshed view. Creating while a row exists is an update. A credential replacement must not appear anywhere in the returned view.

**Done when**: a save without a credential keeps the old one and still reports configured; a save with a new credential replaces it and the response contains only a configured indicator; changing provider family returns the integration to `configured_unverified`.

### 2.5 — Implement removal and the integration lifecycle audit events

Add removal to the integration service and record audit events for created, updated (list changed key names only), tested, disabled and removed, through the existing audit writer with root-tenant attribution and security relevance set. Audit payloads contain key names, provider family, sender address and derived availability before/after — never a value, fragment or length. Removal deletes properties (destroying the credential) and leaves delivery records intact with a null integration reference.

**Done when**: the five event types appear for their scenarios, removal cascades properties, historical delivery rows survive, and no audit payload contains credential material.

### 2.6 — Assemble the integration view with configured indicators only

Add the read-side assembly: presence, provider family, sender identity, non-secret settings, a per-secret-key configured flag derived from row presence, the `enabled` switch, last-tested and health timestamps, and the derived availability. When no integration exists, return a well-formed not-configured view instead of an error. The view must be a distinct response shape from the storage model and must not include encrypted values or any secret-derived length.

**Done when**: a serialized response for a configured integration contains no ciphertext and no secret value, and a not-configured deployment returns the not-configured view with no error.

### 2.7 — Implement the derived availability resolver

Create `backend/app/services/email/platform_email_availability.py` with the availability enum and a view type, and implement the precedence exactly as specified: no row → not configured; row exists but disabled → not configured (short-circuit); otherwise the latest terminal attempt wins with failure as the tie-break at equal timestamps; no terminal attempt (or only a pending one) → configured not yet verified. Scope attempt selection to the current integration reference so attempts made while unconfigured cannot taint a new integration. Expose one function used by both the settings view and every visitor-facing availability read.

**Done when**: unit-covering cases produce each of the four states, a disabled integration with a past success reads not configured, and an equal-timestamp success/failure pair reads failing.

## Phase 3 — Platform mail dispatch seam and delivery records

### 3.1 — Add the platform delivery service (open and close one attempt)

Create `backend/app/services/email/platform_email_delivery_service.py`. Provide an open call that writes the pending record (consumer, recipient, sender when known, nullable integration reference, optional account and correlation references) and a close call that transitions it once to delivered or failed with the reason and delivery timestamp. Refuse a second close of the same record. A delivery record never receives a body, subject, link, token or credential.

**Done when**: a pending record transitions exactly once, a second close is a no-op or a typed error, and none of the content fields exist on the record.

### 3.2 — Stamp integration health facts from completed attempts

In the same service, update the integration row on a completed attempt: last-tested time only for the test consumer, and last-success or last-failure time (plus the failure reason, and clearing the reason on success) for every terminal outcome. Perform this in the same transaction as the record close so the view and the delivery evidence cannot diverge. The failure reason is the provider-supplied message with credential-bearing fragments redacted.

**Done when**: a success clears the previous failure reason, a failure stamps time and reason, and the test consumer updates last-tested without mislabeling a lifecycle send as a test.

### 3.3 — Add provider selection and the property adapter

Create `backend/app/services/email/platform_email_providers.py`. Provide one function mapping the provider family to the existing provider class (SMTP, SendGrid, Resend) with no new provider implementation, and one function adapting the decrypted integration properties into the exact property names the provider reads, injecting the integration's sender address (and sender name where supported). Reject unsupported families with a typed error.

**Done when**: each family resolves to the correct existing class, the adapted property map matches the provider's documented keys, and an unsupported family fails before any network call.

### 3.4 — Implement `PlatformMailDispatcher.send` with a typed outcome

Create `backend/app/services/email/platform_mail_dispatcher.py`. The method accepts consumer, recipient, subject, body, optional account and correlation references. It resolves the singleton, refuses when absent or disabled, decrypts only the credential it needs for this call, opens a delivery record, dispatches exactly one message through the selected provider with a single recipient, closes the record with the true result, and returns the typed outcome. It writes no `NotificationLog`, creates no channel or group, and resolves no tenant.

**Done when**: a successful send writes one delivered record and returns sent; a provider rejection writes one failed record and returns failed with the reason; no tenant notification log or channel row is created in either case.

### 3.5 — Map unavailable and failed paths without raising into callers

Make every failure mode of the dispatcher a returned outcome: not configured, disabled, decryption failure, unknown family and provider exception all become unavailable or failed with a safe reason. Record attempts that occur while unconfigured with a null integration reference (so support can still answer "did it send?"), and never let such a record affect the current integration's derived availability. Log at warning level with consumer and delivery record id only.

**Done when**: each failure path returns an outcome with no exception escaping, unconfigured attempts are recorded with a null integration reference, and no log line contains a credential.

### 3.6 — Add the delivery record query with filters and paging

Add the read query returning newest-first rows filtered by consumer, status and date range with a limit/offset cap. Return metadata only. Keep it usable by support without tenant scoping — the record is platform-scoped by definition.

**Done when**: filters and paging work against seeded rows, the newest-first ordering is stable, and no response row contains content.

## Phase 4 — Platform settings API

### 4.1 — Add the route group, schemas and registration ordering

Create `backend/app/api/v1/platform/email_integration.py` with a router at `/platform/settings/email-integration`, request/response schemas, and `platform::settings` guards (read for reads, manage for writes). Register the router in `backend/app/api/v1/__init__.py` **before** the generic platform settings router so `/platform/settings/{key}` cannot swallow the path; add a comment recording that ordering requirement.

**Done when**: the read path reaches the integration handler rather than the setting-by-key handler, and an unauthenticated request is refused.

### 4.2 — Implement the integration read endpoint

Return the singleton view from the service, including the configured indicators and the derived availability, with the not-configured view when absent. Never return a value or ciphertext. A caller without platform-admin membership receives the standard permission denial.

**Done when**: a platform admin sees provider, sender, configured flags and availability; a tenant admin receives a permission denial and learns nothing about the configuration.

### 4.3 — Implement the save/disable endpoint

Accept the create/update/disable payload, call the integration service, return the refreshed view, and audit the change. A save that omits the credential preserves it; a first save without a credential is rejected. A disable request keeps the configuration and returns the not-configured derived state.

**Done when**: create, update, credential replacement and disable all round-trip through the endpoint; an incomplete payload returns a specific validation message and persists nothing.

### 4.4 — Implement the remove endpoint

Remove the integration with an explicit confirmation signal, return the resulting not-configured view, and audit the removal. The credential is destroyed; historical delivery records remain readable.

**Done when**: after removal the read endpoint reports not configured, a new integration can be created from scratch, and prior delivery rows still list.

### 4.5 — Implement the test-send endpoint

Validate the operator-chosen recipient with the existing email syntax check, refuse when the integration is absent or disabled with the honest unavailable answer, otherwise dispatch through the platform dispatcher with consumer `test_send`, and return the true outcome plus the refreshed availability. Audit the actor, recipient and outcome. Never retry into a success.

**Done when**: a provider-accepting send flips availability to working and updates last-tested; a provider rejection returns failed with the reason and flips availability to failing; a not-configured deployment returns unavailable without sending.

### 4.6 — Implement the delivery-record endpoint

Expose the delivery query with filters and paging under the read guard. Confirm the payload carries consumer, recipient, sender, outcome, timestamps and reason only.

**Done when**: the endpoint returns seeded attempts newest first and no field ever contains message content or a credential.

## Phase 5 — Verification service and public confirmation

### 5.1 — Implement token generation and the keyed digest helper

Create `backend/app/services/tenancy/email_verification_service.py`. Generate a high-entropy URL-safe raw token and compute a keyed digest using a purpose-derived key from the application secret (distinct from the reset-token purpose). The raw token is returned only to the caller for the link; the digest is the only stored pointer. No token or digest is logged.

**Done when**: the same token always digests identically, different tokens digest differently, and no raw token reaches the database.

### 5.2 — Implement issue/supersede with the 24-hour lifetime

Add issuance: mark every prior pending request for the same account and address as superseded, create the new request with the copied address, digest, expiry constant and the request source, and attempt delivery through the dispatcher using the verification consumer and the request id as correlation. Return a typed outcome (sent / unconfirmed / unavailable / throttled) — never a bare success.

**Link route**: the outbound link is `<settings.frontend_base_url>/verify-email?token=<raw>`; `/verify-email` is the public frontend route built in Phase 9.

**Done when**: two issues leave exactly one pending request, the expired request cannot be redeemed, and a deployment with email unavailable returns unavailable while leaving the account unverified.

### 5.3 — Implement single-use consumption with distinct refusal reasons

Add confirmation: digest the presented token, resolve the request, and decide between verified, already verified, expired, used, superseded and unknown. A valid redemption is a conditional pending → used transition that must not succeed twice under concurrency; on success set the account's status to verified and stamp the verified time in the same transaction. **Issue no session and mint no token on this path** — confirmation returns a result only. Re-presenting a token for an already-verified account reports already verified with no write. Record the verification-completed audit event on a real transition only.

**Done when**: a token redeems once, a concurrent double redeem yields one success, a superseded or expired token is refused with its reason, a second open reports already verified without changing rows, and no confirmation response carries a token.

### 5.4 — Implement public resend throttling and status reporting

Add the **required, public** throttled resend path: derive the interval and window from prior request timestamps (no counter table), return a retry hint and send nothing when throttled, and otherwise issue a new request that supersedes the older pending one. Because an unverified user has no session, resend accepts the caller's own address, answers neutrally regardless of whether an account or live request exists, and can never create a second account/workspace or invalidate the existing one. Add the status read (authenticated): email status, verified time, whether a live pending request exists, provider-owned for federated accounts, and the retry hint. The status read must not reveal request history beyond the live-request flag.

**Done when**: a second resend inside the interval is throttled with a hint and sends nothing, a later resend supersedes the previous link, a resend for an unknown address answers identically to a known one, and a federated account reports provider-owned with no actionable resend.

### 5.5 — Add the verification route group and public path allowlists

Create `backend/app/api/v1/auth_verification.py` with the status, resend and confirm routes; register it in the API router. Add **both** the public resend path and the confirm path to the JWT `PUBLIC_PATHS` allowlist and to the tenant-resolution `BYPASS_PATHS` set; keep status authenticated. Resend takes the address and needs no session or tenant header; confirm takes only the token and needs neither.

**Done when**: resend and confirm work unauthenticated and without an `X-Tenant` header, status refuses without a token, and the authenticated paths still resolve the session's tenant context.

## Phase 6 — Registration integration and admission gate

### 6.1 — Add the derived registration availability predicate and typed refusal

In `backend/app/services/email/platform_email_availability.py`, add the registration predicate over the same derived availability: registration is open only when the integration is configured, `enabled`, and not derivably failing (`working` and `configured_unverified` are open; `not_configured` and `failing` are closed). Add a typed, deployment-level refusal (a stable reason code that maps to a single honest message) so callers cannot invent their own wording and the answer is identical for every visitor. No new availability source and no cached flag: the predicate reads the resolver the settings surface reads.

**Done when**: each of the four availability states maps to the specified open/closed answer, and a closed gate carries one stable reason rather than a free-form message.

### 6.2 — Expose the public registration availability probe and enforce the gate before any write

Add the public, account-free probe to `backend/app/api/v1/auth_tenant.py` (registered with the other public tenant-auth paths) returning the derived availability plus whether registration is open. Enforce the same check inside `TenantRegistrationService.register` **before any write** — immediately after the tenancy switch gate and ahead of every validation/write step, so a direct call can never bypass the UI. When closed, refuse with the single deployment-level message and write no account, tenant, membership or verification request.

**Done when**: a closed gate refuses registration with no rows written on the registration tables, the probe answers identically for every visitor, and the refusal cannot be bypassed by calling the register service directly.

### 6.3 — Create self-serve accounts with unverified email status and no session

In `TenantRegistrationService.register`, set the new account's email status explicitly to unverified (rely on the model default, but make it explicit in the construction for readability) and keep the single-transaction account/tenant/root-membership flow intact. Do not send mail inside the transaction and do not mint a token anywhere in the service. The account is created unusable-until-verified by design, not as an interim state.

**Done when**: a registered account reads unverified, the registration transaction is unchanged in shape, no token is produced by the service, and a registration rollback leaves no verification request.

### 6.4 — Issue and attempt verification after the registration commit

In `register_account` in `backend/app/api/v1/auth_tenant.py`, after the commit, call the verification service to issue and attempt a send; **remove the platform-token minting from this path entirely**. Any send failure must be caught and converted to an outcome; it must never roll back the account/tenant/membership, re-raise, or delay the response beyond the send attempt. Pass the request client address into the audit.

**Done when**: registration never issues a JWT, a provider failure leaves the account unverified with the account/tenant intact (no rollback), and a success records one delivered attempt.

### 6.5 — Return the verification-required result without a token

Replace the registration response with a verification-required result: the created workspace identity, the account's starting email status (unverified), and the verification attempt outcome (sent / unconfirmed / unavailable). Write the verification-requested audit event. The response never claims a message was sent when it was not, and carries no access token, token type or other session artifact. The frontend routes to the check-email screen using this result. Do not add an enumeration-sensitive detail (the address is the caller's own input).

**Done when**: the response contains no token or session field for any of the three outcomes, the three outcomes are distinguishable, and the status code is identical across all three.

### 6.6 — Enforce the sign-in admission gate in the platform password path

Extend the platform password authentication in `backend/app/services/tenancy/platform_account_auth_service.py` so a correct password is only half the decision: after the credential verifies, read the account's `email_status` and, for a platform-issued account that is not `verified`, return a distinct typed outcome (a stable `email_not_verified` code plus the resend affordance context) instead of a session. Keep the wrong-password and unknown-account paths returning the existing generic failure so the gate does not widen enumeration. Map the outcome in `login_password` (`backend/app/api/v1/auth_tenant.py`) to the documented refusal with no token minted; federated accounts never reach this path. The existing tenancy-off workspace admission check stays after this gate and its behaviour is unchanged.

**Done when**: an unverified account with the correct password receives the distinct `email_not_verified` refusal and no token, a verified account signs in exactly as today, and a wrong password still returns the single generic failure.

## Phase 7 — Password-reset and password-changed mail path

These tasks were satisfied by the predecessor's shipped implementation rather than rebuilt here:
`PlatformAccountMailService` composes both messages and delivers them through `PlatformMailDispatcher`
(`password_reset` / `password_changed`); `describe_capability` reads the platform availability resolver;
and the reset/redeem/change paths never write `email_status` / `email_verified_at` while their responses
carry the account's verification state.

### 7.1 — Carry reset-link mail through the platform dispatcher

Re-point `PlatformAccountMailService.send_reset_link` (predecessor-owned) to compose the message as today and deliver it via `PlatformMailDispatcher.send` with consumer `password_reset`, the account reference and the reset request id as correlation. Remove the designated-root-tenant-channel resolution from this path. Return the predecessor's existing outcome vocabulary mapped from the dispatcher outcome (sent / unavailable / failed). Do not change token lifetime, single use, throttling or session invalidation.

**Done when**: a reset request with a configured integration creates one delivered delivery record with consumer `password_reset` and sends the link, and no tenant channel is read.

### 7.2 — Carry the password-changed notice through the platform dispatcher

Re-point `PlatformAccountMailService.send_change_notice` the same way with consumer `password_changed`. The notice contains no link or credential. The predecessor's change flow keeps returning its delivery outcome, and a failure never blocks the password change.

**Done when**: a password change records one `password_changed` attempt, the change succeeds when delivery fails, and the response reports the true outcome.

### 7.3 — Re-point reset-mail availability to the platform resolver

Replace the capability probe's availability source in `PlatformPasswordLifecycleService.describe_capability` with the platform availability resolver. The probe stays public and account-free: it reports only deployment-level availability (available, or unavailable with the same message for every visitor), never per-address behaviour. Ensure the reset request path records an attempt for every request that reaches the integration, including attempts while unconfigured.

**Done when**: the probe reflects not-configured, configured-unverified, working and failing states, and the confirmation after a reset request is identical for matching and non-matching addresses in every state.

### 7.4 — Keep password reset from verifying and report the block on completion

Leave verification state entirely outside the reset and change flows: neither the reset redemption nor the password-change path writes `email_status` or `email_verified_at`, and the reset mail body never implies that completing a reset activates the account. The completion outcome the predecessor returns carries the account's verification state so the completion surface can state plainly that an **unverified account is still blocked from sign-in until verification** and offer the resend route; a verified account is unaffected. Token lifetime, single use, throttling, password rules and session invalidation stay owned by `platform-user-password-reset`.

**Done when**: a reset on an unverified account leaves it unverified and unable to sign in, the completion outcome exposes that state, and no reset/change code path writes either verification field.

## Phase 8 — Frontend platform settings UI

### 8.1 — Add the platform email API client module

Create `frontend/src/api/platformEmailApi.ts` using the shared `apiClient`: typed read, save/disable, remove, test-send and delivery-list calls plus the availability union and view types. No `any`. Types mirror the backend view and never include a secret field.

**Done when**: all five calls are typed, the module compiles under strict TypeScript, and no type exposes a credential value.

### 8.2 — Build the email integration card

Create `frontend/src/components/platform/EmailIntegrationCard.tsx` matching the prototype: provider family, sender identity, a credential **configured** chip, availability with the four states and their explanatory line (last success time / last failure time and reason / saved-but-unproven / switched off), and the actions appropriate to the state (configure, edit, send test, disable, remove). Render the not-configured variant when absent. All copy through `t()`.

**Done when**: each of the four states renders with distinct copy and a correct action set, and the card never renders a credential field.

### 8.3 — Build the integration edit dialog

Create `frontend/src/components/platform/EmailIntegrationDialog.tsx`: provider-family selector, sender address and optional sender name, SMTP-only relay host/port/username/TLS fields, and one credential field whose placeholder communicates "stored — leave blank to keep it" when a credential already exists. Client-side validation mirrors the server rules; server field errors render inline. Use the dialog error standard for API failures. On success invalidate the integration query and close.

**Done when**: editing pre-populates every non-secret value, the credential field is blank and marked configured, saving blank preserves it, entering a new value replaces it, and an invalid port or sender is blocked before submit.

### 8.4 — Build the test-send dialog

Create `frontend/src/components/platform/TestSendDialog.tsx`: shows the from sender and provider, a validated recipient input, a sending state, and the true outcome — delivered with the time, or failed with the provider reason. On completion invalidate the integration and delivery queries so status and last-test time update without a reload. Refuse to open against a not-configured integration.

**Done when**: a success shows working and the new last-test time, a failure shows the reason and failing, and no success copy appears on failure.

### 8.5 — Build the disable and remove confirmations

Create `frontend/src/components/platform/RemoveIntegrationDialog.tsx` covering both destructive actions: disable keeps configuration and credential and explains that availability reads not configured while off; remove requires an explicit acknowledgement that the credential is destroyed and email stops until reconfigured. Return focus and clear errors on close.

**Done when**: disable leaves the card with configuration intact and availability not configured, remove returns the card to not configured, and neither action fires without the acknowledgement.

### 8.6 — Add the delivery record table and wire everything into platform settings

Create `frontend/src/components/platform/PlatformDeliveryRecordTable.tsx` (consumer, recipient, outcome, time, failure reason; empty states for not configured and no attempts) and extend `PlatformSettingsPage` to host the card and table beside the existing tenancy switch, with an explicit note that platform email is independent of the switch. Add all new locale keys to `en.json` under the platform settings namespace.

**Done when**: the page shows the integration and the delivery record, every mutation refreshes the surface without a manual reload, and a string scan of the new files finds no hardcoded copy.

## Phase 9 — Frontend verification UI and i18n

### 9.1 — Add the verification API client module

Create `frontend/src/api/verificationApi.ts` with typed status, public resend and public confirm calls, the status/outcome/refusal unions, and the retry hint. Confirm carries only the token; resend carries the caller's address — both are callable without a session. Extend the existing registration client in `frontend/src/api/tenantAuthApi.ts` so `RegisterAccountResult` no longer carries a token and instead carries the verification-required outcome.

**Done when**: all three calls are typed and match the backend responses, the registration result type has no token field, and the module compiles with no `any`.

### 9.2 — Add the shared verification resend hook and throttle state

Create `frontend/src/hooks/useVerificationResend.ts`: one hook shared by the check-email screen and the sign-in refusal. It owns the in-flight flag (deduplicating repeat clicks), the throttled retry hint/countdown with the "try again later" state, and the last honest outcome (sent / unconfirmed / unavailable). It holds no verification token and no persistent state, and never asserts a send the API did not report.

**Done when**: a throttled retry disables the action until the hint elapses, a repeated click during an in-flight request sends nothing, and the unavailable outcome never renders as sent.

### 9.3 — Build the check-email screen and route sign-up to it

Create `frontend/src/pages/auth/CheckEmailPage.tsx` matching the prototype's check-email state: the address the visitor registered with, instructions to open the link, the honest sent / unconfirmed / unavailable line from the registration result, the resend action with its throttle state, and the 24-hour expiry note. Extend `SignUpPage` to keep the verification-required result in local state and **route to the check-email screen instead of signing in or entering onboarding**; never call the auth store with a token from registration. Add the check-email route.

**Done when**: every registration outcome lands on the check-email screen, no token is stored or used, onboarding is never reached from registration, and a resend updates the message without creating a second account.

### 9.4 — Build the verification result page and its public route

Create `frontend/src/pages/auth/VerifyEmailPage.tsx` handling token presence and the three outcomes: success (directs the user to sign in, states that nothing else was unlocked, link spent), expired (with request-a-new-link), and already used (with route forward). It calls confirm once on mount, never writes the token to storage, and issues no session. Register the public route.

**Done when**: each server outcome renders its own panel, a missing token renders the unusable panel rather than an error page, a repeat open reports already used with no further effect, and the page never signs the user in.

### 9.5 — Add the email-not-verified refusal and resend to the sign-in page

Extend `LoginPage`'s platform password form: when the sign-in response is the distinct `email_not_verified` outcome, render the actionable refusal (what to do, how to verify) with the shared resend action and throttle state, and offer a route to the check-email screen. Wrong credentials must continue to render the single generic auth failure with no verification detail; federated sign-in is untouched. Never store a token on this path.

**Done when**: the unverified refusal is distinct from the generic failure, resend is available from the refusal, and no state or token is written to the auth store.

### 9.6 — Build the verified-only account settings page and finish routes and i18n

Create `frontend/src/pages/account/AccountSettingsPage.tsx` matching the prototype: account card with name, role, email address and a verified badge, verified-on time, and no verification prompt, dismiss control or banner — the page is only reachable by an already-verified session. Add the `/account` protected route and the `/verify-email` public route in `AppRouter`, and add all remaining locale keys to `en.json`. Do not mount a verification banner in `AppShell`; an account-menu entry, if kept, appears only when the claims carry the typed `platform_account` marker.

**Done when**: the account page renders verified state only and has no prompt/dismiss/banner, both routes resolve, no shell banner exists, and no new string bypasses `t()`.

## Phase 10 — Forgot-password and password-changed UI integration

### 10.1 — Build the shared deployment-level availability notice

Create `frontend/src/components/email/PlatformEmailAvailabilityNotice.tsx`: one presentation component that renders the same "email delivery is not configured / is failing" message for every visitor, sourced from the availability fact the reset entry point already receives. It must not accept an address or vary per account. Add its locale keys.

**Done when**: the component renders identical copy in every state for every visitor and exposes no per-address input.

### 10.2 — Integrate the availability notice into the reset entry point

Extend the predecessor's `ForgotPasswordPage` (when present) to render the shared notice above the form and beside the neutral confirmation whenever the capability probe or the request response reports unavailable/failing. Never let the confirmation vary per address. If the predecessor page has not landed yet, add the integration point as the availability prop/state contract and wire it when the page exists; record the unfinished dependency in the change notes rather than inventing a second reset page.

**Done when**: an unavailable deployment shows the honest notice before and after submission, the confirmation is identical for known and unknown addresses, and no "sent" claim appears.

### 10.3 — Report the password-changed delivery outcome honestly

Extend the predecessor's `ChangePasswordPage` (when present) to render the returned password-changed delivery outcome: delivered, or unavailable/failed with a plain explanation, without blocking or downgrading the success of the change itself. Reuse the shared notice where the wording fits.

**Done when**: a change with email unavailable shows the change succeeded and the notice failed, never claims the notice arrived, and offers the next step.

### 10.4 — Add reset-mail availability to the sign-in page

On `LoginPage`'s platform password form, add the forgot-password entry point (if not already supplied by the predecessor) and the deployment-level reset-mail unavailable note when the availability fact is unavailable. Show the federated note where the flow already distinguishes provider-managed sign-in. Keep the note identical for all visitors and free of address-specific behaviour.

**Done when**: an unavailable deployment shows the note on the sign-in page, the entry point is absent on blocked workspaces, and no per-address behaviour is introduced.

### 10.5 — State the verification requirement on the reset completion surface

Extend the predecessor's reset completion surface (when present) to read the verification state returned on completion and state plainly that an unverified account is **still blocked from signing in** until the address is verified, with the shared resend action; a verified account sees the ordinary completion. The copy must not imply that resetting the password activated the account, and the surface must never issue a session.

**Done when**: completing a reset on an unverified account shows the verification block with a resend route and no session, the verified case is unchanged, and no copy claims the reset verified the address.

## Phase 11 — Tests

### 11.1 — Backend tests for the secret registry entry and platform-scope crypto

Extend `backend/tests/core/test_secret_registry.py` for the new platform-scope location and add a crypto test under `backend/tests/services/` proving round-trip, record-binding (AAD) rejection and null-tenant scope. Assert no helper logs plaintext (monkeypatched logger) and that the verification digest is classed as hashed, not envelope, if registered.

**Done when**: the registry suite passes with the new location, a cross-record decrypt fails, and the crypto tests assert scope binding.

### 11.2 — Backend tests for validation, credential preservation and availability precedence

Add `backend/tests/services/test_platform_email_integration_service.py` covering per-family validation, unknown keys, first-save-without-credential rejection, credential preservation on update, replacement, provider-family change resetting health, and remove cascading properties while retaining delivery rows. Add `backend/tests/services/test_platform_email_availability.py` covering all four states plus: disabled short-circuit with a past success, equal-timestamp failure tie-break, pending-only = configured unverified, and unconfigured attempts not tainting a new integration.

**Done when**: every precedence rule is asserted with a named case and no test expects a credential in any response.

### 11.3 — Backend tests for the dispatch seam and delivery recording

Add `backend/tests/services/test_platform_mail_dispatcher.py` using the existing provider tests' fakes: assert each family selects the right provider, exactly one send occurs with one recipient, one delivery row is created and closed, no `NotificationLog`/`NotificationChannel` row is created, unavailable/disabled/decryption-failure paths return typed outcomes without raising, and unconfigured attempts record a null integration reference.

**Done when**: the suite proves the seam writes platform records only and never touches tenant notification tables.

### 11.4 — Backend API tests for the integration routes and permissions

Add `backend/tests/api/v1/test_platform_email_integration_api.py`: read/save/disable/remove/test-send/deliveries happy paths; not-configured read; validation failures writing nothing; a tenant admin refused with no configuration detail; route ordering (the read resolves the integration rather than a setting key); and a serialized response containing no ciphertext. Assert the test-send updates derived availability.

**Done when**: all route tests pass against a real database session and the permission test asserts a refusal with no leaked fields.

### 11.5 — Backend tests for verification tokens, registration and non-enumerability

Add `backend/tests/services/test_email_verification_service.py` and `backend/tests/api/v1/test_email_verification_api.py`: digest determinism, supersede-on-new-request, 24-hour expiry boundary, single-use and concurrent double-redeem, already-verified repeat, expired/used/superseded reasons, resend throttle with retry hint, neutral resend for unknown addresses, federated provider-owned status, and the public resend/confirm paths without a session. Add registration cases proving: a closed gate refuses with zero registration rows written; an open gate creates the account/tenant/membership but returns **no token**; unverified status persists; post-commit send failure leaves the account/tenant intact and reports the real outcome; and one attempt row is written per attempt.

**Done when**: the API tests run against a real database, assert exactly one redeemable request per account and address, and assert no registration response carries a session token.

### 11.6 — Backend tests for reset/change mail carriage and the capability probe

Add `backend/tests/services/test_platform_account_mail_path.py`: reset and password-changed attempts are recorded with their consumers, the message body contains the link only in the outbound payload (not in any record), no tenant channel lookup occurs, and the capability probe maps each availability state to the same visitor-facing answer. Assert the password change succeeds when delivery fails, and assert a completed reset on an unverified account leaves `email_status` unchanged and sign-in still refused while its completion outcome reports the verification requirement.

**Done when**: the tests prove delivery rows carry no link or token, the probe never discloses account existence, and reset never verifies.

### 11.7 — Backend migration and schema-constraint tests

Add `backend/tests/db/test_platform_email_schema.py`: the singleton constraint rejects a second integration row; a duplicate `(integration, key)` property is rejected; a duplicate token digest is rejected; removing the integration sets delivery `integration_id` to null and cascades properties; a pre-existing account row backfills as verified with a verified timestamp while a new row defaults to unverified; the fixture confirms the migrated database is at the latest revision. Include one negative test per constraint.

**Done when**: the schema tests pass against the migrated test database and each constraint has a failure case.

### 11.8 — Frontend tests for every new surface and state

Add under `frontend/src/__tests__/`: `PlatformEmailIntegrationCard.test.tsx` (four states), `EmailIntegrationDialog.test.tsx` (populate, preserve, replace, validation), `TestSendDialog.test.tsx`, `PlatformDeliveryRecordTable.test.tsx`, an extended `PlatformSettingsPage.test.tsx` (no reload refresh), `CheckEmailPage.test.tsx` (three outcomes, resend throttle, no token), `VerifyEmailPage.test.tsx` (success/expired/used/missing token, never signs in), `AccountSettingsPage.test.tsx` (verified-only, no prompt/banner), an extended `SignUpPage.test.tsx` (routes to check-email, stores no token), a `useVerificationResend.test.ts` (in-flight dedupe, throttle) and `LoginPage.emailNotVerified.test.tsx` (distinct refusal, resend, generic wrong-password unchanged). Run with the JSON reporter.

**Done when**: the new tests pass and the existing auth/platform tests still pass.

### 11.9 — End-to-end test of configure → test send → register → verify → sign in

Add `e2e/tests/platform-email.spec.ts` with mocked-backend flows for the operator path (configure, test send success and failure, disable, remove) and the visitor path (registration refused when unavailable with nothing written; register with sent email landing on check-email; register with a post-commit send failure; sign-in refused while unverified with resend; open a valid link and then sign in; open an expired link), plus at least one real-backend variant labelled as real backend integration for the registration → verify → sign-in round trip.

**Done when**: the mocked specs pass in CI, the real-backend spec passes locally against the migrated stack, and no mocked flow ever receives a token from registration.

## Phase 12 — Documentation and master updates

### 12.1 — Apply the master product spec updates

Apply the instructions in `spec-change.md` and the PRD: the platform email section in notification integration, the gated/no-session registration and sign-in admission changes in multi-tenancy, the email-verification and operator-obligation changes in foundation platform, and the credential-family addition in secret protection. Keep the tenant channel material unchanged. Business language only.

**Done when**: every listed product file reflects the capability and no implementation detail appears.

### 12.2 — Apply the master architecture updates and create the platform email module page

Apply the instructions in `architecture.md`: system overview (new section, derived availability, credential scope, `PlatformEmailDelivery`, one ≤15-node diagram), secret-protection architecture (platform-scope envelope), multi-tenancy and identity module pages (unverified registration, platform-scoped mail, provider-owned federated accounts), and the Control Center component table. Create `docs/master/architecture/modules/platform-email.md` with the sender/consumer, registration-verification and reset-delivery diagrams and the four-state model; add it to the architecture README. Do not modify the Agent Runtime or Communication Hub pages.

**Done when**: the new module page exists, every listed architecture file is updated, and every diagram stays within the node limit.

### 12.3 — Apply the master data-model updates

Apply the instructions in `data-model.md`: the platform-scoped tenant-less entity family in the overview, the Platform Email section in operations entities, the account verification fields and verification request in tenancy entities, the platform-scope protected-property note and the hashed-digest note in security entities, and no change to licensing. Names, relationships and business rules only.

**Done when**: every listed data-model file is updated and no storage type, index or code appears.

### 12.4 — Apply the master technology, QA and operations references

Update the technology code-reference module (platform settings routes, the mail dispatcher, the verification service, the registration availability gate and sign-in admission check, the new UI surfaces and locale file), the QA test-plan module for platform email and verification, and the operations runbook: how an operator configures and verifies the integration, what "configured but not verified" means, how to read the delivery record for a support question, what happens to registration and sign-in when the integration is unavailable or failing, and how an unverified user resends. Note that tenant channels are unchanged and platform email is configured once at the platform level.

**Done when**: a developer can navigate to every new symbol from the technology docs, the tester has a module test-plan entry, and an operator has a written configure/verify/troubleshoot path.

### 12.5 — Run the final consistency pass over change docs, master docs and code

Re-read `tech-spec.md`, `implementation-plan.md` and the change docs against the shipped code: every referenced path exists, every named symbol appears in the Code Reference Map, no document contains code, SQL, DDL, migration content or API JSON, and the phase checklist is fully checked off. Confirm no new resource type, permission or platform setting key was introduced.

**Done when**: the path check reports zero missing files, the symbol check reports zero missing map entries, and the plan and spec agree with each other and with the code.

## Completion Checklist

- [ ] Migration generated, reviewed and applied; the database reports the latest revision as head
- [ ] Exactly one platform email integration can exist; the singleton constraint is enforced
- [ ] Integration credential is envelope-encrypted under the platform scope and registered in the secret registry
- [ ] No response, log, audit entry or delivery record ever contains a credential value, fragment or length
- [ ] Saving without a credential preserves it; a replacement is never echoed back
- [ ] No platform setting key or pointer exists for the integration
- [ ] Availability is derived only: not configured / configured-not-verified / working / failing, with failure as the equal-timestamp tie-break
- [ ] Platform mail reuses the existing SMTP, SendGrid and Resend providers with no channel row and no recipient group
- [ ] Platform sends write `PlatformEmailDelivery` and never a `NotificationLog`
- [ ] Test send reports the true outcome and moves the derived status
- [ ] `platform::settings` guards every integration route; tenant admins are refused with no configuration detail
- [ ] Verification links are digest-only at rest, single-use, 24-hour, superseded on resend, and throttled
- [ ] Registration is refused before any write when the integration is not configured, disabled or failing; the message is the same for every visitor
- [ ] Registration creates the account, workspace and root membership but returns no session or token; the UI lands on check-email, never onboarding
- [ ] A post-commit verification send failure leaves the account and workspace intact, unverified, with an honest outcome and a resend path
- [ ] An unverified platform account cannot sign in, and the correct-password refusal is the distinct `email_not_verified` outcome with resend; wrong password stays generic
- [ ] Public resend is throttled and neutral, supersedes older requests, and never creates a second account or workspace
- [ ] Confirmation consumes the token and sets verified with the verified time in one transaction, issues no session, and directs the user to sign in
- [ ] Password reset never writes verification state; completion on an unverified account states the block and offers resend
- [ ] Existing accounts are backfilled verified at migration; only new registrations start unverified
- [ ] No document or surface claims an account can sign in or use its workspace while unverified
- [ ] Reset and password-changed mail are carried by the platform dispatcher; predecessor token lifetime, throttling and session invalidation are untouched
- [ ] Reset confirmation is identical for matching and non-matching addresses in every availability state
- [ ] Verification result page handles success, expired, already-used and missing token
- [ ] All new UI copy goes through i18next `t()` with keys in `en.json`
- [ ] Backend and frontend test suites pass with no new regressions
- [ ] End-to-end specs pass, including the real-backend registration → verify → sign-in case
- [ ] Master product, architecture, data-model, technology, QA and operations docs updated
- [ ] No new service, no new trust path, and no new endpoint in Agent Runtime or Communication Hub
