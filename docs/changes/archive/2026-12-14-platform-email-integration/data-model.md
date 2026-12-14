# Data Model Changes: Platform Email Integration

Domain model only — no storage types, indexes, constraints, or migration content.

Platform lifecycle mail happens **before any workspace exists** (registration verification) or
**while an account spans several workspaces** (password reset / password-changed). Every entity
below is therefore **platform-scoped and carries no tenant reference**: no `tenant_id` column, no
foreign key to a tenant, no route through `NotificationChannel`. Tenant notification channels,
recipient groups and their delivery log are untouched by this change.

**No credential, no message body, no link and no raw token are modelled anywhere.** Credentials
live only as a platform-scope protected property value; the verification token exists only as a
one-way digest; platform mail delivery records carry metadata about the attempt, never its content.

**Dependency (owned by `platform-user-password-reset`, do not redesign):** `PasswordResetRequest`,
`PlatformUser.credential_version`, `password_changed_at`, `credential_invalidated_at` and
`is_federated`. This change only re-points that change's *mail carriage* to the platform
integration; its reset/change flow, token lifetime, single-use rules and throttling stay as
specified there. This document adds no reset token or reset-state field. **Password reset is not
verification:** completing a reset never changes `PlatformUser.email_status` and never satisfies the
sign-in admission gate below — an unverified account stays blocked after a successful reset.

---

## 1. New Entities

### Credential protection applies — platform scope, no tenant

- The integration's secret property (`PlatformEmailIntegrationProperty.encrypted_value`) is
  protected with the **platform scope** of the existing envelope scheme — a **platform-scoped,
  tenant-agnostic** context, resolved with **no tenant id and no tenant parent**. It is bound to
  `(platform scope, table, column, record id)`, so a ciphertext cannot be replayed into another
  record, another column, or any tenant. The secret column is registered in
  `backend/app/core/secret_registry.py` like every other protected column.
- Platform mail is sent **only by Control Center** (the only service that connects to the database
  and the only service that holds the key), and the secret is decrypted **only at send time**. Agent
  Runtime and Communication Hub never receive the value, and no internal API returns it.
- Every surface shows only a **configured / not-configured** indicator. Omitting the property on
  update preserves the stored value; a replacement is never echoed back — not in a response, a
  form, a confirmation, a log, an audit entry, or a delivery record.
- The property is **not** reachable through any tenant-scoped read path: there is no tenant id to
  filter by and no channel record to join through.

### `PlatformEmailIntegration`

Exactly one integration is in force at a time — **singleton**. The row is a first-class entity, not
a `PlatformSetting` entry (boundary stated in *Modified Entities*). It stores **objective facts
only**; availability is derived, never a field.

```mermaid
erDiagram
    PlatformEmailIntegration ||--o{ PlatformEmailIntegrationProperty : "is configured by"
    PlatformEmailIntegration |o--o{ PlatformEmailDelivery : "carries sends for (retained after removal)"
    PlatformEmailIntegration {
        uuid id
        string singleton_key "fixed sentinel value; at most one integration row exists"
        enum provider_family "smtp | sendgrid | resend"
        string sender_address "From address used for all platform mail"
        string sender_name "optional sender display name"
        boolean enabled "operator on/off switch; independent of the tenancy switch"
        datetime last_tested_at
        datetime last_success_at
        datetime last_failure_at
        string last_failure_reason "provider-supplied reason; never a credential value"
        uuid updated_by_id "platform admin who last changed the integration"
        datetime created_at
        datetime updated_at
    }
    PlatformEmailIntegrationProperty {
        uuid id
        uuid integration_id
        string key "provider setting name, e.g. relay host, port, username, api base, credential"
        string encrypted_value "protected at rest under the platform secret scope"
        boolean is_secret "disclosure flag only — never returned in clear"
        datetime created_at
        datetime updated_at
    }
```

Business rules:

- **Singleton, enforced on the model.** The fixed `singleton_key` is the model-level guard: there
  is exactly one addressable integration, so there is never ambiguity about which configuration a
  lifecycle message used. Removing the integration removes the row (returning the product to
  *not configured*), and a new integration is created from scratch.
- **Provider family reuses what the platform already supports** (SMTP relay, SendGrid, Resend) — the
  same three families as the tenant email channels. No new provider is introduced by the model.
- **Availability is derived, never stored.** There is no `status` attribute: no caller, import or
  migration can assert a health state that no attempt earned. Every surface computes one closed
  four-value vocabulary from the facts below (see *Derived availability*).
- **Health timestamps are facts of the last real send**, whichever consumer produced it; a test send
  updates them exactly like a lifecycle send. After a failure the derived state reports **failing**
  until a later send succeeds.
- **`enabled` is the operator switch, independent of `multi_tenancy_enabled`.** A disabled
  integration keeps its configuration (and its credential) but sends nothing, and derives as
  **not configured** so the product never implies mail will go out. Platform mail works identically
  with multi-tenancy on or off.
- **The integration is invisible to tenants.** It is not a notification channel, is not listed in
  any tenant's channel set, and is never adopted by or exported to a tenant.

#### Derived availability (not stored)

| Displayed state | Computed from |
|---|---|
| **Not configured** | no integration row, or `enabled` is false |
| **Configured — not yet verified** | row exists and is `enabled`, but no successful send has ever been recorded |
| **Working** (with last-success time) | the latest terminal attempt succeeded |
| **Failing** (with failure time and reason) | the latest terminal attempt failed; at equal timestamps the failure wins |

Only terminal attempts count (a `pending` attempt proves nothing), and attempts recorded while no
integration existed carry no integration reference and cannot colour a later one. Because the state
is a function of recorded send outcomes, it cannot lie: "configured" never renders as "working", only
a real successful attempt earns **working**, and there is no field to toggle or backfill by hand. The
product reads this one state everywhere — platform settings and every visitor-facing email-dependent
step see the same derived fact.

### `PlatformEmailIntegrationProperty`

Mirrors the tenant `ChannelProperty` shape — one row per configuration key, secret or not — but is
**bound to the platform integration and to nothing else**.

Business rules:

- **One value per key.** `(integration, key)` identifies a property; saving the form replaces the
  row set rather than accumulating stale keys.
- **Secret values are write-only.** A secret property is protected at rest, surfaced only as
  *configured*, and preserved when a save omits it. A non-secret property (host, port, sender
  domain) is returned as a readable value.
- **No tenant binding.** Unlike `ChannelProperty` — which inherits its tenant scope from its channel
  — this property has no tenant to inherit: its protection scope is the platform scope, permanently.
- `is_secret` is a **business statement about disclosure**, not a claim about storage: every value
  in this table is protected, secret or not.
- Removing the integration cascades its properties; the credential is thereby destroyed, not orphaned.

### `PlatformEmailDelivery`

One immutable record per platform email attempt. **This is a dedicated platform-scoped record and
deliberately does not reuse the tenant `NotificationLog`.**

```mermaid
erDiagram
    PlatformEmailIntegration |o--o{ PlatformEmailDelivery : "carries sends for"
    PlatformUser |o..o{ PlatformEmailDelivery : "is the account mail concerns (nullable)"
    EmailVerificationRequest |o..o{ PlatformEmailDelivery : "correlates with carriage of"
    PlatformEmailDelivery {
        uuid id
        uuid integration_id "historical reference; null once the integration is removed"
        enum consumer "registration_verification | password_reset | password_changed | test_send"
        string recipient_address "address the attempt was made to"
        string sender_address "sender identity in force at send time"
        enum status "pending | delivered | failed"
        string error "provider failure reason; never a body, link, token or credential"
        uuid platform_user_id "nullable; null when the address has no account (non-enumerable reset)"
        uuid correlation_id "nullable; the verification or reset request this attempt carried"
        datetime created_at
        datetime delivered_at
    }
```

**Why not reuse the tenant `NotificationLog`:**

1. `NotificationLog.channel_id` is mandatory and points at a **tenant-owned** notification channel.
   Recording platform mail there would require a phantom channel inside some tenant — which is
   exactly the "designate a root-tenant channel" design this epic removes.
2. `NotificationLog.tenant_id` is mandatory at the database level. Platform mail would be
   mis-attributed to a tenant and would then appear in **that tenant's** delivery log, breaking
   "platform email is invisible and untouchable from any workspace".
3. `NotificationLog.body` is mandatory text. A rendered platform email contains the verification
   link or reset link — persisting it would be a **second copy of a credential at rest**. The
   predecessor change already had to redact that field for account mail; a platform record that
   simply never has a body removes the hazard instead of policing it.
4. `source_type` is the tenant notification vocabulary (SOP / AGENT / MANUAL / intervention). The
   platform taxonomy is *consumer* — `registration_verification`, `password_reset`,
   `password_changed`, `test_send` — and belongs on a platform record, not inside a tenant enum.
5. Retention and query paths diverge: tenant channel records are cleaned up with their tenant and
   read only through tenant filtering, while platform delivery must survive tenant deletion and be
   answerable by address across the whole deployment by support.

Business rules:

- **Metadata only.** A delivery record never stores a message body, subject, link, token, or any
  credential value or fragment.
- **Append-only, one row per attempt.** The only permitted change is `pending` → `delivered` /
  `failed` with `delivered_at` and `error`; the record is never rewritten or deleted for convenience.
- **The record is the answer to "did it send, and why not?"** — sender, consumer, recipient, time
  and failure reason, without consulting logs.
- **The recipient may be an address with no account.** `platform_user_id` is nullable by design:
  reset requests are recorded for every address that reaches the integration, so sufficiency of the
  record never depends on account existence and cannot become an enumeration oracle.
- **`correlation_id` is a loose reference, not a hard dependency** — the verification or reset
  request it carried can expire or be superseded while the delivery record stays as evidence.
- **Delivery evidence outlives the configuration.** Removing the integration destroys its properties
  (and the credential) but leaves past delivery records readable, with `integration_id` cleared to a
  historical null: "we sent it at the time" stays answerable after a re-configuration.

### `EmailVerificationRequest`

A single-use, time-limited request to confirm the address a platform account registered with. It is
the mechanism behind the **mandatory** sign-in admission gate: sign-in stays blocked for a
platform-issued account until one of these requests is successfully redeemed. Only a **digest** of
the token is modelled. The request is **account-scoped and tenant-agnostic** — it carries no tenant
and no workspace, because verification happens before any workspace context exists.

```mermaid
erDiagram
    PlatformUser ||--o{ EmailVerificationRequest : "requests verification of"
    EmailVerificationRequest |o..o{ PlatformEmailDelivery : "is carried by"
    EmailVerificationRequest {
        uuid id
        uuid platform_user_id "owning platform account; no tenant, no workspace"
        string email "address being verified, copied at issue time"
        string token_digest "one-way digest of the single-use token; never the token"
        enum status "pending | used | expired | superseded | revoked"
        enum request_source "registration | resend | operator_assisted"
        datetime expires_at
        datetime created_at
        datetime consumed_at
    }
```

Business rules:

- **Account-scoped, not workspace-scoped.** Belongs to a platform account, carries no tenant. A
  registration creates the account (and its tenant and root membership) first; verification only
  marks the address confirmed on that same account. Nothing here is filtered or resolved by tenant.
- **Bound to the address registered at the time.** `email` is copied onto the request, so the token
  confirms the address it was issued for. Verification never creates, forks or invalidates an
  account, tenant or workspace.
- **Mandatory, not optional.** A pending request is the *only* way to admit a platform-issued
  account: sign-in is refused until a request is redeemed. A failed or missing verification mail
  leaves the account `unverified` and therefore unadmitted — it never silently grants access.
- **Single use, single-use digest.** Only `pending → used` redeems, stamping `consumed_at`; a
  `used`, `expired`, `superseded` or `revoked` request can never be redeemed again. Opening a used
  link reports "already verified" with no further effect. `token_digest` is a one-way digest; the raw
  token appears once in the outbound mail and is never stored, logged or returned. Digests are
  unique, so a presented token maps to at most one request.
- **At most one `pending` request per account and address.** Creating a new request (registration or
  resend) first marks that account's existing `pending` request(s) for the same address
  `superseded`, so there is never more than one redeemable request — a resend invalidates the older
  link instead of multiplying them. Resend throttling is derived from `created_at` of prior requests;
  no counter entity is added.
- **Expiry.** Every request carries `expires_at`; a request past it can no longer redeem and resolves
  as `expired` by fact (a derived reading of `expires_at`), prompting the user to request a new one.
  `used`, `superseded` and `revoked` are recorded facts; exactly one terminal state per request.
- **Non-enumerability.** Nothing in the verification surface reveals whether an address has an
  account or a live request: requesting again always answers identically. `revoked` exists for
  operator action and for a future account/address change, not as a user-visible state.
- **Confirmation is one transaction.** Redeeming a request consumes the token (`pending → used`,
  `consumed_at` stamped) **and** flips `PlatformUser.email_status` to `verified` with
  `email_verified_at` stamped, atomically — a token can never be consumed without admitting the
  account, and an account is never admitted by a stale, superseded or expired token.
- **Federated accounts get no request.** Users who sign in through an identity provider have no
  platform-issued credential, are not gated by `email_status`, and receive no platform verification
  mail.
- **Retention.** Terminal requests are kept as business records of a security event; they expire by
  fact rather than being deleted on use.

### Cross-entity uniqueness & immutability rules

| Rule | Meaning |
|---|---|
| One integration | At most one `PlatformEmailIntegration` row exists at any time (singleton sentinel). |
| Availability is never stored | The four-state availability is computed from `enabled` plus recorded attempt outcomes; there is no status field to set, import or backfill. |
| No parallel reset model | `PasswordResetRequest`, its token and the account's `credential_version` remain owned by `platform-user-password-reset`; this change adds no duplicate reset entity, reset-token field or credential-version field. |
| One value per setting key | At most one property row per `(integration, key)`; a credential replacement overwrites, never duplicates. |
| One redeemable verification | At most one `pending` `EmailVerificationRequest` per account and address; any newer request (registration or resend) supersedes the earlier `pending` one. |
| Unique token digest | A token digest identifies exactly one request, ever. |
| Verification is the only admission path | A platform-issued account is admitted only when `email_status = verified`; only a redeemed verification request sets it, and token consumption + account admission commit together. Federated accounts are not gated by the field. |
| Password reset never verifies | `PasswordResetRequest` completion leaves `PlatformUser.email_status` untouched; a reset on an unverified account does not admit it. |
| Grandfathering at rollout | Accounts that exist when verification ships are backfilled `verified`; only new self-serve registrations start `unverified`. |
| One delivery row per attempt | Delivery records are append-only evidence; no retry may be recorded as a silent success or folded into a prior row. |
| Delivery evidence outlives configuration | Removing the integration deletes its properties (and the credential) but never its historical delivery records. |
| Immutability of account email | The verified address is the one registered; changing an address (and its re-verification) is out of scope for this change. |

---

## 2. Modified Entities

### `PlatformUser` — email verification state (sign-in admission gate)

The account gains **verification state only**. `PasswordResetRequest`, `credential_version`,
`password_changed_at`, `credential_invalidated_at` and `is_federated` are owned by
`platform-user-password-reset` and are shown here for context, not re-specified or duplicated.
This change supersedes that predecessor's "designated root-tenant notification channel" design; its
reset, change and password-changed-notification flows stay in force and only their mail carriage
moves to `PlatformEmailIntegration`.

`email_status` is an **admission gate, not advisory state**: a platform-issued account may sign in
(and reach any workspace) only when it is `verified`. An `unverified` account is refused at sign-in
with an email-not-verified message that offers a resend, and has no workspace access. The gate
applies to **platform-issued** accounts only; federated accounts are provider-owned and are not
gated by this field.

Registration and rollout rules:

- **Registration leaves the account `unverified`.** Self-serve registration still creates the
  account, its tenant and the creator's root membership **atomically**, but does **not** issue an
  authenticated session and leaves `email_status = unverified` until the address is confirmed. No
  "pending registration" entity is introduced, and **no session or token artifact is stored** for the
  pending state — the account row plus its `EmailVerificationRequest` are the whole record.
- **Confirmation admits the account.** Redeeming a verification request flips `email_status` to
  `verified` and stamps `email_verified_at` in the same transaction that consumes the token (see
  `EmailVerificationRequest`).
- **Grandfathering at rollout.** Every account that already exists at migration is backfilled
  `verified` (with `email_verified_at` set), so nobody who registered before the feature is
  retroactively locked out. Only new self-serve registrations from rollout onward start `unverified`.
- **Password reset does not bypass the gate.** `platform-user-password-reset` never writes
  `email_status`; completing a reset on an unverified account leaves sign-in blocked until the
  address is verified.

```mermaid
erDiagram
    PlatformUser ||--o{ EmailVerificationRequest : "requests verification of"
    PlatformUser |o--o{ PlatformEmailDelivery : "is the account mail concerns"
    PlatformUser {
        uuid id
        string sub "OIDC subject or platform-issued identifier"
        string email "unique; exactly one platform account per address"
        string display_name
        string password_credential "hashed platform-issued credential; absent for federated users"
        boolean is_federated "no platform credential; no platform verification mail"
        int credential_version "OWNED BY platform-user-password-reset"
        datetime password_changed_at "OWNED BY platform-user-password-reset"
        datetime credential_invalidated_at "OWNED BY platform-user-password-reset"
        enum email_status "unverified | verified — sign-in admission gate for platform-issued accounts"
        datetime email_verified_at "null while unverified"
        datetime first_seen_at
        datetime last_seen_at
    }
```

Added business fields:

| Field | Meaning |
|---|---|
| `email_status` | The **sign-in admission gate** for a platform-issued account. Self-serve registration starts `unverified`, which blocks sign-in and all workspace access; confirmation moves it to `verified` and admits the account. Existing accounts are backfilled `verified` at rollout. Federated accounts are provider-owned and are not gated by this field. |
| `email_verified_at` | When confirmation happened; makes "verified since" answerable. Set together with `email_status = verified` (including for grandfathered accounts at backfill). |

Notes:

- **One account per address.** `email` is already unique, which is what makes "we confirmed the
  address registered at the time" and the reset flow's non-enumerable confirmation meaningful.
- **No verification counters or flags beyond these two.** Resend throttling is derived from request
  history; there is no stored "pending registration" or session artifact.
- **Blocked, not suspended.** `unverified` blocks admission and workspace use, but it is still not a
  tenant/lifecycle status: nothing in the model implies suspension, restriction or pending approval,
  and the account is not deleted or reassigned while unverified.
- **Do not add a session or verification-flag entity here.** Session invalidation remains the
  predecessor's `credential_version`; verification is a property of the account.

### `TenantAuditEvent` — new platform email event types

Platform email changes and sends are auditable on the **existing** audit entity; no new audit store
is introduced. Following the house rule, platform-level events attribute to the root tenant.

| New event type | Actor | Recorded outcome |
|---|---|---|
| platform email integration created | platform admin | provider family, sender address, keys supplied (names only) |
| platform email integration updated | platform admin | which keys changed (names only), derived availability before/after |
| platform email integration tested | platform admin | test recipient address and true send outcome |
| platform email integration disabled | platform admin | disabled state |
| platform email integration removed | platform admin | removal confirmation |
| platform email verification requested | account holder or anonymous requester | address status, not address history |
| platform email verification completed | account holder redeeming a link | account id, timestamp |

Rules:

- **Never a credential.** No event `detail` may contain a credential value, fragment, length, or
  hash; the audit vocabulary names settings and outcomes only.
- **Per-send evidence is the delivery record, not the audit trail.** Only the **test send** is
  audited in addition to its delivery row, because it is an operator action on the configuration;
  ordinary lifecycle sends are answered from `PlatformEmailDelivery`.
- **Security relevance.** Integration changes, test sends, disable and removal and the two
  verification events carry `is_security_relevant = true`.
- **Identifiers** follow the existing lower-snake vocabulary:
  `platform_email_integration_created`, `platform_email_integration_updated`,
  `platform_email_integration_tested`, `platform_email_integration_disabled`,
  `platform_email_integration_removed`, `platform_email_verification_requested`,
  `platform_email_verification_completed`.

### `PlatformSetting` — explicitly unchanged (boundary)

`PlatformSetting` remains the **tenancy switch and other tenant-agnostic flags**; the email
integration is **not** a setting value and **no platform setting key stores, points at, or enables
it**.

Decision — **no pointer/feature-flag key is added**, and the reasoning the architect/developer must
mirror:

- **The integration row itself *is* the configuration state.** Its existence plus its `enabled` flag
  and the recorded send outcomes answer "configured?", "on?" and "working?" — a pointer key would be
  a second truth that can drift from the row it points at.
- **Storing the credential in a setting value would break the secret model.** A `json` setting value
  is a disclosure-shaped surface (returned wholesale by settings reads) with no per-record binding;
  the property entity gives the credential its own protected, record-bound, never-returned home.
- **Platform mail must work with `multi_tenancy_enabled` on or off**, so nothing about it may depend
  on the tenancy switch — it is configured in platform settings but is not a setting value.
- If the team later needs a rollout switch, it belongs on the integration (`enabled`), not in
  `PlatformSetting`.

**Wording reconciliation for the architect:** product/architecture language calls platform email "a
platform setting" because it is configured **in platform settings** and is platform-scoped. In the
model it is a first-class entity, not a `PlatformSetting` row — the two statements must never be
reconciled by moving the credential into a setting value.

### `NotificationLog` / tenant notification channels — unchanged

No new source types and no schema change. Platform mail does **not** flow through the tenant delivery
log (see the rationale above), and tenant email channels keep their current shape, scoping and
delivery semantics.

### Confirmed unchanged by the verification-gate revision

Making verification a hard gate changes **business rules only** — no shape change to the rest of the
model:

- **`PlatformEmailIntegration` availability stays derived.** There is still no stored `status`; the
  four-state availability (not configured / configured-not-verified / working / failing) remains a
  computation over `enabled` plus recorded attempt outcomes. Sign-in gating reads this derived state
  (registration and resend are offered only when the integration can send) but never introduces a
  stored flag.
- **`PlatformEmailDelivery` stays as designed.** Append-only, metadata-only (consumer, recipient,
  sender, outcome, failure reason, correlation) — still no body, link, token or credential, and
  `platform_user_id` still nullable.
- **The platform-scope secret context is unchanged.** `PlatformEmailIntegrationProperty.encrypted_value`
  is still protected under the platform scope (no tenant, no tenant parent), bound to
  `(platform scope, table, column, record id)`, decrypted only by Control Center at send time.

---

## 3. Removed Entities/Fields

**Nothing shipped is removed.** No entity, column, or enum value is dropped by this change; tenant
notification channels, recipient groups and `NotificationLog` are untouched.

Superseded items from the *pending, unimplemented* `platform-user-password-reset` design — removed
from that plan before shipping, never from the database:

| Superseded plan item | Replacement |
|---|---|
| A platform setting designating a root-tenant notification channel as the account-lifecycle sender | `PlatformEmailIntegration` (first-class platform entity, no channel designation) |
| `password_reset` / `password_changed` added to the tenant `NotificationLog.source_type` enum | `PlatformEmailDelivery.consumer` (`password_reset` / `password_changed` among others) |
| Redacting the rendered mail body on tenant delivery records for account mail | `PlatformEmailDelivery` records that never store a body at all |

---

## 4. Schema File References

Schema files are the source of truth (`source.schema: backend/app/db/models/`).

| Concern | File |
|---|---|
| New `PlatformEmailIntegration` + `PlatformEmailIntegrationProperty` | `backend/app/db/models/platform_email_integration.py` (new) |
| New `PlatformEmailDelivery` platform-scoped delivery record | `backend/app/db/models/platform_email_delivery.py` (new) |
| New `EmailVerificationRequest` | `backend/app/db/models/email_verification_request.py` (new) |
| `email_status` / `email_verified_at` on the account | `backend/app/db/models/platform_user.py` |
| New platform email audit event types | `backend/app/db/models/tenant_audit_event.py` |
| Explicitly unchanged — platform mail does not use the tenant delivery log | `backend/app/db/models/notifications.py` |
| Explicitly unchanged — no integration key or credential in settings | `backend/app/db/models/platform_setting.py` |
| Model exports | `backend/app/db/models/__init__.py` |
| Protection registration of the new secret column (platform scope, no tenant) | `backend/app/core/secret_registry.py` |

Migration note: the change reaches the database through the project's standard workflow — one
autogenerated Alembic revision under `backend/alembic/versions/`, reviewed for `down_revision`
chaining, correct enum-type handling and a reversible downgrade. The revision also **backfills every
existing `PlatformUser` to `email_status = verified` with `email_verified_at` set** (grandfathering
accounts that predate the gate), so only new self-serve registrations start `unverified`; the default
for new rows stays `unverified`. No DDL, migration or test code belongs in this document (see
`AGENTS.md`).

---

## 5. Master Data Model Update Instructions

| File | Update |
|---|---|
| `docs/master/data-model/overview.md` | Add a cross-domain invariant: **platform-scoped, tenant-less entity family** — the platform email integration, its protected properties, its delivery records and account email verification requests carry no tenant reference and are never filtered by tenant; platform lifecycle mail happens before any workspace exists. Add a second invariant: **email status is a sign-in admission gate** for platform-issued accounts (`unverified` blocks sign-in and all workspace access; only a redeemed verification request admits the account; federated accounts are not gated; accounts existing at migration are grandfathered `verified`). Add `PlatformEmailIntegrationProperty` to the **Security — Key Store & Protected Secrets** diagram (protected at rest under the platform scope, no tenant parent) and list it in that section's protected-credential narrative. Keep the Operations module summary row's "notification delivery" wording tenant-specific and mention platform email delivery separately. |
| `docs/master/data-model/modules/operations/entities.md` | Add a **Platform Email** section (diagram + descriptions): `PlatformEmailIntegration` (singleton, provider family, sender identity, `enabled`, health timestamps, and the **four-state availability derived** from them — no stored status field), `PlatformEmailIntegrationProperty` (per-key protected values, platform scope, no tenant), `PlatformEmailDelivery` (consumer vocabulary `registration_verification` / `password_reset` / `password_changed` / `test_send`, recipient, outcome, failure reason, correlation; **never body/link/token/credential**). State the boundary explicitly: this is **not** a `NotificationChannel`, is not tenant-owned, does not appear in tenant channel lists or `NotificationLog`, and remains available with multi-tenancy on or off. Note that the derived availability is what registration and verification-resend depend on (registration is offered only when the integration can send), so it must stay derived, never a stored status field. Add `backend/app/db/models/platform_email_integration.py` and `backend/app/db/models/platform_email_delivery.py` to the `**Sources**` line. |
| `docs/master/data-model/modules/tenancy/entities.md` | Add `email_status` and `email_verified_at` to the `PlatformUser` block, and extend its table row to describe `email_status` as a **sign-in admission gate** — platform-issued accounts are admitted only when `verified`, `unverified` blocks sign-in and all workspace access, and federated accounts are provider-owned and not gated by the field. Record the **grandfathering rule** (accounts existing at migration are backfilled `verified`; only new self-serve registrations start `unverified`) and that self-serve registration still creates account + tenant + root membership atomically but leaves the account unverified with no session issued. Add `EmailVerificationRequest` to the module diagram (`PlatformUser \|\|--o{ EmailVerificationRequest : "requests verification of"`) with its status/source enums, `token_digest`, expiry and consumed time; note it is account-scoped and tenant-agnostic, at most one `pending` per account+address (earlier ones `superseded`); add a table row and list `backend/app/db/models/email_verification_request.py` in `**Sources**`. In the `PlatformSetting` row note that the platform email integration is a first-class entity **not** held as a setting key. Add the platform email audit event types to the `TenantAuditEvent` description and note that no event carries a credential value. |
| `docs/master/data-model/modules/security/entities.md` | Add `PlatformEmailIntegrationProperty.encrypted_value` to the **protected secret surfaces** list, noting it is bound to the **platform scope** (no tenant, no tenant parent), is never returned to any client, and surfaces only as *configured*; record that `is_secret` governs disclosure, not storage. Note the one-way `EmailVerificationRequest.token_digest` is a hash class value, never encrypted and never reversible. |
| `docs/master/data-model/modules/licensing/entities.md` | No change — the integration carries no quota dimension; noted here so the update pass does not invent one. |

House-style reminder for the update pass: names, generic types, relationships and business rules
only — no storage types, no indexes, no code.
