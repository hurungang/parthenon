# Rollback — Platform Account Lifecycle

Rollback procedures for the platform-issued account lifecycle: the platform email integration, email verification and its admission gates, and self-service password reset/change.

Part of the [capability rollback hub](../rollback-change-specific.md). Execute **Steps 1–2** of the [general rollback runbook](../rollback.md) first, and its **Steps 6–7** afterwards.

> **Boundary rule:** account-lifecycle work runs in Control Center only. Agent Runtime and Communication Hub have no mail path, no verification or reset token, no platform credential, and no database access — never restore a rollback by granting either service access to any of them. The Communication Hub's platform-token check delegates to Control Center; a new hub paired with a reverted Control Center fails closed.

Rollback is **code-only by default**. Both revisions are additive, so the previous build runs unchanged against the new tables and columns. Choose the level deliberately and state which one was taken.

---

## Platform Email Integration

The platform-scoped sender for registration verification, password reset, password-changed notices and operator test sends, together with the registration-availability and sign-in verification gates it drives.

*Historical annotation: `platform-email-integration` (migration `8f3940ed743a`).*

### Trigger Conditions

- The integration or the verification gate behaves incorrectly and the release must be withdrawn while keeping data
- Verification mail is not delivered although the provider is healthy, or registration availability disagrees with the recorded state
- The grandfathering backfill is suspected of missing existing accounts (users refused as email-not-verified immediately after upgrade)

### Level 1 — Code-only rollback (recommended)

1. **Disable the integration** in platform settings. Send nothing while the incident is investigated; keep the configuration for a re-enable. Do not remove it — removal destroys the credential.
2. Tell support what disabling means: verification and reset mail stop, self-serve registration closes automatically (refused up front, nothing written), and newly registered unverified accounts cannot sign in. Existing verified accounts and OIDC-federated sign-in continue, so the product looks healthy.
3. **Redeploy the previous Control Center and Web UI together.** Leave Agent Runtime and Communication Hub as they are; they have no mail change.
4. Leave the migration applied. `alembic current` stays at the new head; the previous code ignores the new tables and columns.
5. State the consequences: the verification gate disappears with the old code, so registration no longer requires a working integration and new accounts are neither blocked nor prompted; mailed verification links point at endpoints the old build does not serve; reset mail returns to whatever the previous build supported; verification requests and platform delivery records remain in the database as support/security evidence and are ignored by the old build.
6. Verify sign-in, self-serve registration, OIDC sign-in, tenant notification channels and the rest of the product behave as before; confirm `alembic current` still reports the new head.

### Level 2 — Schema rollback (only when the new objects must be removed)

1. Roll back code first so nothing writes to the objects about to be dropped.
2. **Export before downgrading.** The platform delivery record is the support evidence for every attempt and the verification requests are the security record of issued and consumed links; both are lost on downgrade and have no other copy. Export them with the integration's non-secret view (never its credential).
3. Confirm no verification or password data must be retained for audit. If it must, stop — do not downgrade.
4. Downgrade one revision and confirm `alembic current` reports the prior revision.
5. What is lost: the integration, its properties and credential (mail stops until reconfigured); all platform delivery records; all verification requests (outstanding links unusable); both `platform_users` columns. On reapply the grandfathering backfill marks **every** existing account verified — including accounts registered during the rolled-back window — so record them before downgrading and review after reapply.
6. Appended enum values cannot be removed by PostgreSQL; that part of the downgrade is a no-op and is safe because the old code ignores unknown values.
7. Password-reset tables, tokens and credential-generation columns are owned by the password-reset revision and are **not** touched by this downgrade.

---

## Platform User Password Reset and Change

Self-service reset from the sign-in page, signed-in password change, the password-changed notice, and account-wide session invalidation by credential generation.

*Historical annotation: `platform-user-password-reset` (migration `2fa75d5b298e`, applied after `8f3940ed743a`).*

### Trigger Conditions

- Reset or change behaves incorrectly, or the release must be withdrawn while keeping data
- Redeemed links are not ending other sessions, or a valid pre-change token still works (also a security defect — see the runbook)

### Level 1 — Code-only rollback (recommended)

1. Revert **Control Center, Communication Hub, and the Web UI together** to the previous known-good build. Agent Runtime needs no revert (no change) but restarts with the backend set.
2. Order is the reverse of deploy: **Web UI and Communication Hub first, Control Center last**. Never leave a new Communication Hub paired with a reverted Control Center — its platform-token validation call would 404 and platform-account MCP access would fail closed.
3. Leave the migration applied. The previous code ignores the extra table, columns and enum values; platform tokens minted by the new build carry an optional credential-generation claim the previous build ignores, so they keep validating.
4. Outstanding reset links fail by behaviour, not by schema: the endpoints no longer exist after revert. Expect a support spike and use the documented administrator fallback in [the account-recovery runbook](../../operations/runbooks/account-recovery.md).
5. Record the security caveat: the previous build does not compare credential generations, so a reset performed during the new-build window no longer forces sign-out of other sessions, and previously invalidated platform tokens validate again until they expire (8-hour lifetime). If immediate account-wide sign-out is required, rotate the platform signing secret as a deliberate maintenance action — it also signs out super-admin sessions, so confirm which variable is actually set on the containers first.
6. Verify with the deployment checks that apply without the new endpoints (sign-in, OIDC, tenant channels, the rest of the product) and confirm `alembic current` still reports the new head.

### Level 2 — Schema rollback (only when the new objects must be removed)

1. Roll back code first.
2. **Export the reset-request rows.** They are the security record of issued, consumed, expired and revoked attempts; the downgrade destroys them and there is no other copy.
3. Downgrade one revision and confirm `alembic current` reports the prior revision.
4. What is lost: the reset-request table and all its rows (outstanding and historical links become unusable and unrecoverable); the three `platform_users` columns, including change/invalidation timestamps. Passwords already changed stay changed — the hashed credential lives elsewhere; only the generation and timestamps disappear.
5. Added enum values cannot be removed; those parts are no-ops and safe.
6. Generations are gone, so validation is once again signature and expiry only — the same 8-hour token caveat as Level 1.
7. Verify sign-in, OIDC sign-in, tenant channels and the Web UI render normally; `alembic current` matches the recorded baseline.

---

## What Neither Level Rolls Back

- Credentials replaced during the window (by design — the user's chosen password persists).
- Audit events, platform delivery records, verification requests and settings written during the window; a code-only rollback leaves them readable and ignored.
- A database restore to the pre-deployment backup reverts **all** data to that point and is a last resort only.

## Guardrails

- **Configure and test before relying on registration.** Rollback or disable closes self-serve registration; tell support rather than working around the gate.
- **Keep `FRONTEND_BASE_URL` and `CREDENTIAL_VAULT_KEY` stable.** A wrong base URL makes valid links unusable; a changed or lost vault key makes the platform credential undecryptable until it is re-entered.
- **Never create a tenant notification channel for platform mail.** A reset request arrives before any tenant context exists.
- **Export before any downgrade.** Platform delivery records, verification requests and reset-request rows have no other copy and are the evidence for support and security review.
- **Treat a reset that does not end every session, or invalidation that is not effective on the next validation, as a security incident** — not merely a reason to roll back.

For operator triage see [runbooks/platform-email.md](../../operations/runbooks/platform-email.md) and [runbooks/account-recovery.md](../../operations/runbooks/account-recovery.md).
