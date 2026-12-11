# Rollback — Tenancy and Licensing

Rollback procedures for workspace tenancy, strict tenant isolation, built-in agent identities, and licence tier defaults.

Part of the [capability rollback hub](../rollback-change-specific.md). Execute **Steps 1–2** of the [general rollback runbook](../rollback.md) first, and its **Steps 6–7** afterwards. All four procedures are **data-preserving by preference**: keep the schema and roll back code unless the tenant or licence tables genuinely must be removed.

> **Boundary rule:** only Control Center connects to the database. Never grant Agent Runtime or Communication Hub database access during a rollback.

---

## Multi-Tenancy

Enabling or reverting workspace tenancy. The switch is data-preserving and audited; it can be turned off and on repeatedly without data loss.

*Historical annotation: `multi-tenant-support` (migration chain `31c0e0bc9990` → `b8e4f2a6c9d1`).*

### Trigger Conditions

- Tenant resolution rejects legitimate traffic at scale (`tenant.resolution` non-`resolved` outcomes in the Control Center log)
- Signed tenant-header verification failures block all internal calls (`tenant.signature` in AR/CH logs — typically a signing-key mismatch, fixable without rollback by aligning the key and restarting Control Center first)
- Root-tenant adoption was incomplete (`tenant.adoption` ERROR in the Control Center log) and cannot be re-run safely
- Sustained cross-tenant isolation-probe signals require reverting to single-tenant posture while investigated

### Steps

1. **Disable the tenancy switch first (if enabled).** Turn off `multi_tenancy_enabled` in Platform Settings. This restores exact single-tenant behaviour (middleware inert, provider registry platform-wide), keeps all data, and is audited. Do **not** roll back images while the switch is on — pre-tenant code cannot operate against tenant-bound data paths. Completion: tenant-free requests succeed, the settings toggle is recorded, and no tenant-resolution rejections appear.
2. **Roll back all service images together.** Control Center, Agent Runtime, Communication Hub, and the Web UI move as one unit — the middleware and signed-header changes span all three backend services; mixed versions are unsupported. Restart via `parthenon.ps1` in the standard order (infrastructure → Control Center → Agent Runtime → Communication Hub → frontend). The additive migration chain does **not** need to be downgraded; it is backward compatible with the previous code. Completion: all services healthy at the previous versions, single-tenant smoke checks pass, and the recorded revision matches.
3. **Downgrade the database only if the tenant tables must be removed.** The downgrade drops the tenant tables and the tenant reference columns on existing tables. Tenants, memberships, invitations, tenant audit events, per-tenant OIDC configuration, and any rows written while tenancy was on are unrecoverable except from backup — export them first. Completion: tenant tables absent and the pre-tenancy revision active.

### What Cannot Be Rolled Back

- **Tenant data created after enabling** — disabling the switch keeps it; a migration downgrade drops it.
- **Root-tenant adoption backfill** — existing rows keep their root-tenant references after switch-off (harmless in single-tenant mode, reused if tenancy is re-enabled).
- **Tenant deletions performed while enabled** — delete cascades are permanent; the slug becomes reusable and prior data is unrecoverable except from backup.
- Restoring the pre-deployment PostgreSQL backup reverts **all** data to that point, not just tenancy state.

### Guardrails

- Do **not** roll back images while `multi_tenancy_enabled` is still on — disable the switch first.
- Do **not** remove `TENANT_CONTEXT_SIGNING_KEY` from only some services — the three services are version-rolled together or not at all.
- Do **not** downgrade the tenancy chain while any tenant data still needs to be preserved.
- Do **not** grant direct database access to Agent Runtime or Communication Hub.

---

## Strict Tenant Isolation

Rollback of the strict tenant plane: signed internal tenant headers, adopted (never NULL) tenant ownership, and per-tenant MCP slug scoping.

*Historical annotation: `strict-tenant-isolation` (migrations `b8c9d0e1f2a3`, `c9d0e1f2a3b4`).*

### Trigger Conditions

- Sustained 401s on internal data-plane routes from legitimate internal traffic that cannot be traced to missing or stale headers (see the [strict-isolation troubleshooting runbook](../operational-runbooks.md))
- Tenant lookups fail at scale after migration — expected rows are not visible, typically because NULL rows were not adopted
- Per-tenant MCP slug or identity-provider scope constraint violations block legitimate registrations

### Steps

1. **Roll back services in reverse order: Communication Hub → Agent Runtime → Control Center.** Stop forwarding traffic on the newest behaviours first, then restart in reverse order so certificates bootstrap with Control Center up. Completion: all services healthy at the previous image versions.
2. **Code rollback, schema kept (the common case).** No downgrade is required: the pre-change code tolerates the non-null tenant columns and treats all rows as root-owned, which matches the adopted state. Completion: internal calls succeed and single-tenant smoke checks pass.
3. **Database downgrade only with a full code rollback.** The downgrade restores the schema only (platform-wide slug uniqueness, global partial indexes, nullable tenant references) — it does **not** re-NULL adopted rows. Once any code performing strict own-tenant matching has served traffic, re-NULLing makes those rows invisible. Only downgrade if you are also rolling the application code back to a build that still understands the shared-NULL slot, and verify NULL-row counts against the pre-flight baseline afterwards.

### Guardrails

- Do **not** re-NULL adopted rows (do not treat the downgrade as a data reversal) once strict matching has served traffic.
- Do **not** roll back service images one at a time — the signed-header contract spans CC, AR, and CH; roll them together in reverse order.
- Do **not** run the downgrade without the pre-deployment PostgreSQL backup and the pre-flight NULL-row counts.
- Do **not** grant direct database access to Agent Runtime or Communication Hub.

---

## Built-In Agent Identities

Rollback of the second agent-identity kind: platform-managed principals with no token surface, bounded by a licence dimension.

*Historical annotation: `builtin-agent-identities` (migration `b3c4d5e6f7a8`).*

The common rollback is **code-only** — the schema tolerates the previous build.

### Trigger Conditions

- Identity-list or tenant-usage reads return 500 with a missing-column error (usually an unapplied migration — verify first)
- Built-in identity creation is offered where the credential declaration should have refused it
- Quota enforcement on the built-in dimension misbehaves at scale

### Steps

1. **Code-only rollback (preferred, always safe).** Redeploy the previous Control Center and Web UI images and leave the migration applied. The discriminator and credential-declaration columns are non-null with server defaults so old inserts still succeed; the licence column is nullable and unread; the extra quota value is one the old code never selects or writes. Old code cannot create built-in identities, so the population cannot grow during the rollback window. Completion: previous images healthy; identity list and tenant usage load; no identity reports a phantom token failure.
2. **Full schema downgrade (only with a full code rollback, after handling new data).** Before downgrading:
   1. **Resolve built-in identities first.** Dropping the discriminator erases the only marker: every built-in row becomes indistinguishable from a provider-backed principal, and the old UI will present phantom token failures and re-authentication prompts that can never succeed. Delete unreferenced built-in identities; deletion is **blocked while any agent type references one**, so re-point those agent types to a provider-backed identity first, or retire and unlink the row before deleting it.
   2. **Export credential declarations** (session, auth type, declared requirement, tool overrides). Dropping the column loses any session declared as requiring no credentials and any tool-level override; on a later re-upgrade those declarations must be re-entered by hand.
   3. **Confirm quota usage rows:** none are written by this capability (the dimension is derived live) — confirm rather than assume.
   4. Downgrade to the recorded pre-change revision (this also steps back through the later secret-protection and licensing revisions) and redeploy the previous images (CC → AR → CH).

### What Is Genuinely One-Way

- **The built-in-identity enum value cannot be removed** — PostgreSQL has no operation to drop an enum value; the downgrade for that statement is a **no-op** by design. After a rollback the value remains unused and ignored by the old code. Do **not** attempt an enum type swap to strip it — that rewrites a column referenced by live data.
- **The discriminator's information is not recoverable** once the column is dropped. Rolling the schema back is only safe when no built-in identity needs to survive.
- The **licence value** is data, not schema: a downgrade does not reverse the tier defaults nor restore earlier per-tenant values (see Licence Tier Defaults below).

### Guardrails

- Do **not** downgrade while built-in identities are still referenced by agent types.
- Do **not** attempt an enum type swap for the built-in-identity value.
- Do **not** grant Agent Runtime or Communication Hub database access during rollback.

---

## Licence Tier Defaults

Rollback of the per-tier plan defaults (free / team / enterprise) and the one-way alignment that raises active licences to their tier default.

*Historical annotation: `license-tier-defaults` (migrations `c4d5e6f7a8b9`, `d5e6f7a8b9c0`).*

### Trigger Conditions

- The platform console fails to load licence dialogs or tier defaults (usually an unapplied migration or a frontend/backend version mismatch)
- Tenant creation or licence assignment fails because tier defaults cannot be read
- Limits resolved from defaults are materially wrong for the business and must be corrected immediately

### Steps

1. **Code-only rollback (schema kept).** Redeploy the previous Control Center and Web UI images together. The tier-defaults table may remain — the previous code does not read it and continues to use its built-in constants. Correct wrong limits through the platform tenants console instead of reverting data where possible; adjusting a licence is a normal, auditable operation. Completion: previous images healthy; tenant list, licence dialog, and tenant creation work.
2. **Schema rollback (rarely appropriate).** Dropping the tier-defaults table permanently loses the editable per-tier defaults; the platform falls back to built-in application constants. The alignment revision's downgrade is a deliberate **no-op** — the previous, lower limits are not recorded anywhere, so limits raised by the rollout stay raised. If a full schema rollback is genuinely required, downgrade to the recorded pre-change revision (stepping back through the later revisions in reverse order), redeploy the previous images, and re-apply any deliberate zero built-in-identity limits that the alignment raised, using the pre-flight export.

### Guardrails

- Do **not** assume the downgrade lowers tenant limits — it cannot.
- Do **not** drop the tier-defaults table to "reset" pricing or quotas; edit the defaults or the licences instead.
- Do **not** roll the Web UI back without Control Center — the console derives presets from the API.
