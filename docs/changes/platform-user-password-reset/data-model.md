# Data Model Changes: Platform User Password Reset & Change

Domain model only — no storage types, indexes, constraints, or migration content.
Platform accounts are **tenant-independent principals**; the same account joins any
number of tenant workspaces through memberships. Everything below is therefore
**account-scoped, not workspace-scoped**: a credential change applies everywhere the
account is a member, and the product must say so.

**No raw tokens and no password material are modelled anywhere.** The account already
holds a hashed password credential; this change adds only a reference to a one-time
reset token, never the token value.

---

## 1. New Entities

### `PasswordResetRequest`

A single, one-time request by an account holder to recover access. Multiple requests
per account are allowed; a newer request invalidates every older pending one.

```mermaid
erDiagram
    PlatformUser ||--o{ PasswordResetRequest : "requests"
    PasswordResetRequest {
        uuid id
        uuid platform_user_id "owning platform account (tenant-independent)"
        string token_reference "opaque one-way reference to the issued token; never the token itself"
        enum status "pending | consumed | expired | revoked"
        enum request_source "sign_in_self_service | resend_link | operator_assisted"
        string request_context "coarse origin context (client family / channel); no raw address history"
        boolean is_superseded "true once a newer request invalidated this one"
        datetime expires_at
        datetime consumed_at
        datetime revoked_at
        datetime created_at
    }
```

Business rules:

- **Account-scoped.** Belongs to a platform account, carries no workspace reference —
  membership is looked up at redemption time, not stored on the request.
- **Single use.** Purpose is met by the `pending → consumed` transition only; a spent,
  superseded, revoked, or expired request can never be redeemed.
- **Older requests die on a new request.** Requesting again marks all preceding pending
  requests `revoked` with `is_superseded = true`, so at most one request per account is
  redeemable at any moment.
- **Token reference only.** `token_reference` is a derived, non-reversible pointer used
  to match a presented link; the raw token value is never modelled or stored, and
  `token_reference` is the only stored pointer to an issued token.
- **Delivery records carry no token.** Password-lifecycle delivery records must not
  retain the reset link or token: a `password_reset` / `password_changed` notification
  either records no body at all or a redacted body with the link/token stripped. A
  persisted rendered mail body is not an acceptable second copy of the credential.
- **Non-enumerable, with one deliberate exception.** For any address with no account, the
  caller receives the same confirmation as for a platform-issued address and no request
  row is created, so the absence of a row is never observable to the caller. The **federated-only
  address is a documented, deliberate exception**: it is told to continue with its
  identity provider. That discloses that the address belongs to an account — an accepted
  enumeration trade-off, chosen because directing the person to the right sign-in path is
  worth more than hiding account existence. No reset row is created in the federated case.
- **Throttling is derived, not stored.** Rate limiting is computed from the account's
  recent request history (`created_at` of prior requests); no counter or bucket entity is
  introduced.
- **Lifecycle end.** `expired` is a derived fact of `expires_at` being in the past;
  `consumed` and `revoked` are recorded facts. Only one terminal state per request.
- **A successful reset signs everyone out.** Completing a reset invalidates every session
  for the account — including the session that performed the reset — and requires a fresh
  sign-in with the new password. No session is re-minted.
- **Retention.** Consumed/expired/revoked requests are business records of a security
  event and are kept for audit value, not deleted on use.

---

## 2. Modified Entities

### `PlatformUser` — session invalidation point

Sessions are currently **stateless** bearer credentials (no persisted session row
exists). The model therefore adds a business fact on the account, not a session entity:
*which generation of the account credential a session belongs to*.

```mermaid
erDiagram
    PlatformUser ||--o{ PasswordResetRequest : "requests"
    PlatformUser ||--o{ TenantAuditEvent : "is the actor of"
    PlatformUser ||..o{ NotificationLog : "receives delivery for"
    PasswordResetRequest ||..o{ NotificationLog : "is the subject of"
    Tenant ||--o{ TenantAuditEvent : "records audit events for"
    Tenant ||--o{ NotificationLog : "owns delivery records for"
    NotificationChannel ||--o{ NotificationLog : "sent through"
    PlatformUser {
        uuid id
        string sub "OIDC subject or platform-issued identifier"
        string email "recovery address used for reset and change mail"
        string display_name
        string password_credential "hashed platform-issued credential; absent for federated users"
        int credential_version "monotonic credential generation; bumped on every password reset or change"
        datetime password_changed_at
        datetime credential_invalidated_at "moment sessions at an older credential generation were last cut off"
        boolean is_federated "no platform credential; password flows not offered"
        datetime first_seen_at
        datetime last_seen_at
    }
    TenantAuditEvent {
        uuid id
        uuid tenant_id "platform-level events attribute to the root tenant"
        enum event_type
        enum actor_type
        uuid actor_id
        string target_resource
        boolean is_security_relevant
        datetime created_at
    }
    NotificationLog {
        uuid id
        uuid tenant_id "root tenant for platform-level mail"
        uuid channel_id "delivery channel used"
        enum source_type "extended with password_reset / password_changed"
        uuid source_id "the reset request or account the mail concerns"
        string recipient
        enum status "pending | delivered | failed"
        datetime created_at
    }
```

Added fields (business meaning only):

| Field | Meaning |
|---|---|
| `credential_version` | Generation counter for the account credential. Every password reset or change advances it; a session carrying an older generation is no longer valid. This is the **invalidation point** — one per account, no per-session rows. |
| `password_changed_at` | When the account's password last changed — supports "password changed" notifications and support questions. |
| `credential_invalidated_at` | When sessions at an older credential generation were last cut off; makes "you were signed out elsewhere" explainable. |
| `is_federated` | Derived convenience flag the product needs to refuse password flows for provider-owned identities. If the team prefers, keep it derived from the absence of a credential rather than stored. |

Notes:

- **One account per address.** An email address identifies at most one platform account —
  a product rule, not a storage constraint. It is what makes "we sent a link if the
  address is known" meaningful, and it is why the federated exception is a single,
  well-defined disclosure rather than an ambiguous one.
- **Reuse the existing session representation — do not add a session entity.** Sessions
  are not persisted today; adding a session table just to support invalidation would
  introduce a new storage owner and a cleanup burden for no product gain.
- **Open question for architecture/tech-spec:** invalidation only works if bearer
  validation (or refresh/renewal) consults the account's current generation. If session
  checking is fully stateless end to end, `credential_version` must be compared at the
  point tokens are re-issued; confirm before implementation.
- **Authenticated change only:** the person performing the change keeps a session minted at
  the new generation; every other device holds an older generation and is refused. This
  does not apply to a reset: a reset re-mints no session at all, invalidating even the one
  that performed it.

### `TenantAuditEvent` — new security event types

Password lifecycle events are auditable business events on the **existing** audit entity;
no new audit store is introduced. Platform-level events attribute to the **root tenant**
(house rule).

| New event type | Actor |
|---|---|
| password reset requested | account holder (or anonymous requester resolved to the account) |
| password reset completed | account holder redeeming a link |
| password reset failed | system, for unusable/expired/reused/throttled attempts |
| password changed | signed-in account holder |

All four carry `is_security_relevant = true`. They attach to the **account** as actor and
target; the workspace is irrelevant because credentials are account-wide.

### `NotificationLog` — new notification source types

The platform already keeps an **immutable per-attempt delivery record** for outbound mail.
Reset-link and password-changed emails reuse it: extend its source types with
`password_reset` and `password_changed`, and record the request (or account) as the
source.

**Password-lifecycle delivery records must not retain the link or token.** The existing
delivery record persists a rendered mail body, so reusing it naively would keep a copy of
the reset link at rest. For the `password_reset` and `password_changed` source types the
recorded body is therefore redacted (link/token stripped) or no body is recorded at all;
`PasswordResetRequest.token_reference` remains the only stored pointer to an issued token.

**Recommendation: do not add an `EmailDeliveryAttempt` entity.** The existing delivery
record already holds channel, recipient, status (`pending` / `delivered` / `failed`), the
error, and the source reference — exactly the audit and delivery-tracking need. A second
delivery entity would duplicate it, split the operator's view of "did the mail go out",
and create two truths for the same attempt. The genuinely new capability is *operator
visibility that email is not configured*, which is a configuration/health fact, not a new
per-attempt record.

---

## 3. Removed Entities/Fields

None. No field is dropped and no entity is retired by this change.

---

## 4. Schema File References

Schema files are the source of truth (`source.schema: backend/app/db/models/`).

| Concern | File |
|---|---|
| New `PasswordResetRequest` entity | `backend/app/db/models/password_reset_request.py` (new) |
| Credential generation / invalidation fields on the account | `backend/app/db/models/platform_user.py` |
| New password lifecycle audit event types | `backend/app/db/models/tenant_audit_event.py` |
| New notification source types for reset / change mail | `backend/app/db/models/notifications.py` |
| Existing account ↔ workspace relationship (unchanged, referenced for context) | `backend/app/db/models/tenant_membership.py` |
| Export of the new model | `backend/app/db/models/__init__.py` |

Changes reach the database through the project's standard schema-change workflow (see
`AGENTS.md`); no DDL or migration content belongs in this document.

---

## 5. Master Data Model Update Instructions

| File | Update |
|---|---|
| `docs/master/data-model/overview.md` | Add an invariant (no new domain module, no new cross-domain edge): **platform accounts are tenant-independent principals**, the same account joins several workspaces via memberships, and password reset requests plus the credential generation/invalidation point belong to the account — a credential change is account-wide, never workspace-scoped. Keep the domain boxes as they are. |
| `docs/master/data-model/modules/tenancy/entities.md` | Add `PasswordResetRequest` to the module ER diagram (`PlatformUser ||--o{ PasswordResetRequest : "requests"`) with its status / source enums, `is_superseded`, and expiry timestamps; add `credential_version`, `password_changed_at`, `credential_invalidated_at` to the `PlatformUser` block; add a row to the entity table for `PasswordResetRequest`; extend the `PlatformUser` description with account-wide credential scope and the session invalidation point; list `backend/app/db/models/password_reset_request.py` in the `**Sources**` line. |
| `docs/master/data-model/modules/tenancy/entities.md` (audit section) | Extend the `TenantAuditEvent` description with the four password lifecycle event types and the rule that platform-level credential events attribute to the root tenant. |
| `docs/master/data-model/modules/operations/entities.md` | Note the new notification source types (`password_reset`, `password_changed`) on `NotificationLog` and state explicitly that password email delivery reuses the existing delivery record — **no new delivery entity**. |

House-style reminder for the update pass: names, generic types, relationships and business
rules only — no storage types, no indexes, no code.
