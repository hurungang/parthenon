# Rollback — Secret Protection

Rollback procedures for tenant secret protection: the external master key, wrapped per-tenant data keys, envelope-encrypted secrets, and the resumable backfill that converts legacy secrets.

Part of the [capability rollback hub](../rollback-change-specific.md). Execute **Steps 1–2** of the [general rollback runbook](../rollback.md) first, then the phase below that matches how far the rollout progressed. The key-custody model and rotation commands are covered in the [tenant secret protection runbook](../operational-runbooks.md) (section 13).

*Historical annotation: `encrypt-tenant-secrets` (migration `ee6af96ab191`).*

> **Custody boundary:** the external master key is held only by Control Center, is identical on every replica, and never appears on Agent Runtime or Communication Hub. The database stores only wrapped data keys. A database dump alone must remain worthless.

---

## Scope and Responsibility

Envelope-protected values — stored as tenant- and record-bound encrypted envelopes — include MCP server and session credentials and OAuth client secrets, model-provider and decision-model API keys, identity-provider client secrets, agent identity tokens, and notification-channel credentials. Per-tenant data keys are stored wrapped and unwrapped in memory only at use time. Only Control Center decrypts; Agent Runtime and Communication Hub hold no key, with a short-lived resolved per-call credential passed through Communication Hub as the accepted exception.

Values that are one-way hashed and never encrypted — user passwords, agent API keys, agent-client keys, and invitation tokens — are outside this rollback path. A legacy single-key format is readable only during rollout; backfill, audit, and rotation are operator operations.

---

## Trigger Conditions

Initiate this rollback if any of the following occur after deploying the secret-protection build:

- Control Center refuses to start on key validation (absent, placeholder, weak, or production-mode key) — fix the key first; this is usually configuration, not a code defect
- Sustained decryption, unwrap, or binding failures after a deploy, clustered per tenant (key-scope or restore mismatch) or platform-wide (key configuration)
- The backfill reports repeated decryption errors that do not clear on resume
- The audit never reaches a clean state: legacy or plaintext-suspect counts stop falling or rise during backfill

---

## Step K1 — Decide Whether Rollback Is Appropriate

- **Before the first envelope write:** code rollback is clean and safe; continue to Step K2.
- **After the first envelope write:** fix forward is the correct response to a code defect. Rolling the build back makes every already-converted value unreadable. Continue to Step K3 only if fix-forward is impossible.

---

## Step K2 — Code-Only / Additive-Schema Rollback (Before Any Envelope Write)

1. Redeploy the previous Control Center image. Agent Runtime and Communication Hub were never changed.
2. The additive migration may be downgraded **only** while no envelope has been written and no rotation run exists; the downgrade removes only what was added. Otherwise leave the schema in place — old code ignores the new tables and columns.
3. Confirm with the audit that the estate is still legacy or plaintext only.

**Completion condition:** previous image healthy; the recorded pre-change revision is active if the schema was downgraded; the audit shows no envelopes; protected reads succeed.

---

## Step K3 — After the First Envelope Write (Practical Point of No Return)

The previous build **cannot read** any value already written or upgraded as an envelope; reads fail closed with no plaintext fallback.

Options, in order of preference:

1. **Fix forward** — redeploy the current build.
2. **Restore the pre-change database backup together with the exact key generation** that was active when it was taken. This loses all data written since the backup and must be agreed before use. A backup is only readable with the master key that was active at that moment.
3. **Re-enter affected credentials** by their owners where the set is small and identifiable (MCP servers and sessions, model and decision providers, identity providers, notification channels) and re-authorize agents.

Do **not** "downgrade" the data by rewriting envelopes as plaintext or legacy ciphertext. Do **not** drop the data-key tables while envelopes exist — that removes the only wrapped keys and makes the values unrecoverable even with the external key.

---

## Step K4 — After Legacy Support Is Retired

Rolling back to a pre-change build is **not possible** without restoring both the pre-change database and the matching key history. Converted plaintext no longer exists anywhere, so it cannot be regenerated.

---

## If the External Key Is Lost

- Loss of the master key makes every envelope-protected secret **unrecoverable by design** — this is the documented security property, not a defect.
- Restore the key from custody first. If custody genuinely has no copy, each tenant must re-enter its credentials and agents must re-authorize.
- Never substitute a placeholder key, attempt brute force, or disable validation to "get running".

---

## Guardrails

- Do **not** rotate or replace `CREDENTIAL_VAULT_KEY` outside the recorded rotation procedure — an un-rotated replacement makes every protected value unreadable.
- Do **not** place key material on Agent Runtime or Communication Hub during an incident — the boundary does not relax.
- Do **not** co-locate the key with a database backup, a container image, or a committed values file.
- Do **not** declare rollback complete until the audit is clean and the first MCP tool call, model call, and OIDC sign-in after restart succeed.
