# Data Model: Workspace Sign-In & Config Clarity

## New Entities

None.

## Modified Entities

```mermaid
erDiagram
    Tenant ||--o{ EmailVerificationRequest : "is the workspace for"
    PlatformUser ||--o{ EmailVerificationRequest : "verifies"

    EmailVerificationRequest {
        uuid id
        uuid platform_user_id
        uuid tenant_id "nullable — workspace this verification was issued for"
        string token_digest "keyed hash only"
        enum status "pending | consumed | superseded | expired | revoked"
        datetime expires_at
        string source
        string actor_ip
        datetime created_at
        datetime consumed_at
    }
```

| Entity | Change | Why |
|---|---|---|
| **Email verification request** | Adds a nullable workspace reference (`tenant_id`). Existing rows stay valid with no workspace; confirmation then derives the workspace from the account's active membership. | The email and landing page must name and continue into the workspace that the verification was issued for, and the binding must be server-side rather than a trusted query parameter. |
| **Tenant membership** | No schema change. Password sign-in now resolves all active memberships, not only the owned/root one. | Enables the chooser and workspace-scoped sign-in without new tables. |

## Removed Entities/Fields

None.

## Schema File References

| File | Change |
|---|---|
| `backend/app/db/models/email_verification_request.py` | Add nullable `tenant_id` FK to `tenants` (`ON DELETE SET NULL`), indexed. |
| `backend/app/db/models/__init__.py` | No new import required; model already registered. |

## Migration & Backfill Outline

1. Add the nullable `tenant_id` column and index — additive, safe for existing rows.
2. No backfill required: pending requests without a workspace keep working; confirmation resolves the account's active membership when the column is empty.
3. Downgrade drops the column and index.

## Master Data Model Update Instructions

- `docs/master/data-model/overview.md` — add the verification-request → tenant edge.
- `docs/master/data-model/modules/identity/entities.md` — add `tenant_id` to the email verification request entity and one rule: the workspace is optional and derived from the account when absent.
- No other domain changes.
