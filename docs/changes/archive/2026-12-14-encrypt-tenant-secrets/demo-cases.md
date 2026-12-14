# Demo Cases: encrypt-tenant-secrets

<!-- This change has no new browser journey: it hardens how tenant secrets are stored,
     returned, rotated, and audited. There are no new screens and no new UI flows.
     A Playwright-driven product demo would not show the behaviour, so the demo is a
     short operator walkthrough against the real database. -->

## Browser Demo

**None for this change.** The only user-visible surface change is that identity-provider
configuration now shows a *configured / not configured* indicator instead of echoing stored
secret material. It is covered by the existing OIDC/system-config screens and their tests;
it is not a standalone demo journey.

## Operator Walkthrough (recommended demo)

Run against the dev stack. Every step is read-only except the backfill, which is already
applied on the dev database.

| # | What it Shows | Command |
|---|---------------|---------|
| 1 | Every secret-bearing location is classified, with no values printed | `cd backend && ../.venv/bin/python -m app.cli secrets-audit` |
| 2 | The same report as machine-readable JSON (for CI/ops) | `cd backend && ../.venv/bin/python -m app.cli secrets-audit --json` |
| 3 | A dry-run conversion reports what would change and writes nothing | `cd backend && ../.venv/bin/python -m app.cli secrets-backfill --dry-run` |
| 4 | Rotation state and recent runs are visible without secrets | `cd backend && ../.venv/bin/python -m app.cli secrets-rotation-status` |
| 5 | Master-key rotation can be rehearsed safely | `cd backend && ../.venv/bin/python -m app.cli secrets-rotate-kek --dry-run` |
| 6 | A tenant's protection can be renewed in batches, resumably | `cd backend && ../.venv/bin/python -m app.cli secrets-rotate-tenant --tenant <slug> --dry-run` |
| 7 | The database itself shows envelopes, not readable secrets | inspect any secret column for the `phnv1$` envelope prefix |
| 8 | Startup warns on an unsafe key in development and refuses in production | run with `ENVIRONMENT=production` and the shipped placeholder key |

## Scenario Details

| # | Feature | What it Shows | Where |
|---|---------|---------------|-------|
| 1 | Secret registry & audit | A complete, repeatable, value-free inventory of protected and hashed credentials | `backend/app/cli.py` (`secrets-audit`) |
| 2 | Legacy conversion | Plaintext OAuth secrets and legacy ciphertext become tenant-bound envelopes | `backend/app/cli.py` (`secrets-backfill`) |
| 3 | Key rotation | Master-key re-wrap and per-tenant re-encryption are resumable and audited | `backend/app/cli.py` (`secrets-rotate-kek`, `secrets-rotate-tenant`) |
| 4 | Startup safety | Unsafe production key configuration is refused with an actionable message | `backend/app/core/startup_validation.py` |
| 5 | API disclosure | Credential surfaces return configured indicators only | `backend/app/core/api_masking.py` and the MCP / identity-provider / model / decision response builders |
