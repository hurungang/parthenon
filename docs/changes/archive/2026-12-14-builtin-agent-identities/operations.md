# Operations Notes: Built-in Agent Identities

Operation-relevant behaviour of the second identity kind on the existing agent principal. No new deployable, no new datastore, no new trust path and no new credential to rotate — the operational surface is threefold: a **quota dimension**, a **deliberate exclusion from token health**, and a **save-time refusal** that must not be mistaken for a runtime auth failure.

Scope flags: `has_db_changes: true` (additive enum value, `identity_kind` backfill, `credential_requirement` backfill), `has_operations_changes: true`. Deploy-time steps live in the migration; this document is for the operator after it ships.

---

## 1. Monitoring

### 1.1 What is new and worth watching

| Signal | Where it comes from | Why it matters | Expected / normal |
|---|---|---|---|
| **Built-in identity count per tenant** | `GET /api/v1/tenant/usage` (live count, derived from records — no counter row, no reconciliation job) | Shows how much of the tier is consumed and how close an evaluation tenant is to the wall | Counts **all statuses** (`active`, `suspended`, `deprovisioned`); retirement keeps the slot, only deletion releases it |
| **Built-in identity limit per tenant** | Same usage read; resolved from an explicit license value, else the tier's plan default (`license_tier_defaults`) | Detects an unexpectedly low limit | Unlicensed tenant → free-tier plan default; active license with a value → that value; active license with **NULL** → that tier's plan default (free 5 / team 25 / enterprise 100); an explicit `0` grants none. With multi-tenancy **disabled** every quota check is inert (unlimited), exactly like the other dimensions |
| **Quota refusals** | 403 with structured payload (`quota_type = builtin_agent_identities`, tier, limit, used, next step) plus a `quota_exhausted` tenant audit row; logs as `Quota exhausted: tenant=... type=builtin_agent_identities ...` | Trend, not incident: a rising refusal rate is a sales/upgrade signal | Refusal blocks **only** identity creation — agent-type create, user invite and execution submission still succeed |
| **Save-time binding refusals** | 422 from agent-type create/update with `error = credential_requirement_failed` or `error = identity_deprovisioned`; response body only, no log line | Confirms the guard fires before a run, not during one | Refusal writes **no** agent-type row; correct product behaviour, not a runtime auth failure |
| **Preflight credential-target count for built-in-bound runs** | `POST /api/v1/internal/token-health/preflight` result | An empty target list is the correct answer; a non-empty list means a built-in identity was misclassified | **Zero targets, verdict `proceed`**, zero `TokenHealthCheck` audit rows |
| **Agent types bound to a built-in identity** | Derived from `agent_types.identity_id` joined to the identity kind | Identifies the population that must be re-pointed when a tenant connects its own provider | Expected during evaluation; should trend down after upgrade |

### 1.2 Token-health dashboards and alerts must exclude built-in identities

This is the operational change most likely to be misread, so it is stated explicitly:

- Built-in identities hold no tokens. Their health state is **not applicable** — never `unknown`, never `expiring`, never `expired`. The classifier returns no state, the dashboard summary neither counts nor itemises them, and preflight writes no audit row for them.
- **No token-expiry alerting exists for these identities and none should be expected.** There is nothing to refresh, nothing to re-authenticate and nothing to warn about. Absence of a token-expiry warning for a built-in identity is correct behaviour, not a gap in the alert rules.
- **The token-health totals count provider-backed identities only, and built-in identities are absent from the totals and from the itemised list — they are not shown as a separate "not applicable" row.** Add a label such as "provider-backed identities only" to any panel or alert built on those totals, otherwise the count is read as "all identities". Adding built-in identities does not change the total (it only adds uncounted records); the total does not shrink merely because evaluation identities exist.
- **Defect guard, not credential incident:** if a built-in identity ever appears in token-health counts, in an itemised health list, as `unknown`/`expired`, or as the target of a `TokenHealthCheck` row, that is an implementation regression in the classification/target-selection path. Raise it as a defect. Do not open a credential incident, do not attempt a re-authorisation, and do not page the provider team.
- Provider-backed behaviour is unchanged: `healthy` / `expiring-within-7-days` / `expired` classification, the `token-expiry` preflight block, re-authorisation and the `AgentIdentityRefreshFailed` alert all continue to apply to `identity_kind = provider_backed` only.

### 1.3 Suggested alerts

| Alert | Condition | Severity | First action |
|---|---|---|---|
| `BuiltinIdentityQuotaSaturation` | A tenant's built-in identity count equals its resolved limit for more than 24 h | Warning | Commercial/onboarding follow-up: offer the upgrade or the connect-your-provider route; not an incident |
| `BuiltinIdentityQuotaRefusalSpike` | Refusals for one tenant above its own baseline over 1 h | Warning | Confirm the structured 403 reached the client (not a generic error); check whether an automated or scripted client is retrying in a loop |
| `BuiltinIdentityTokenHealthLeak` | Any built-in identity counted, itemised or audited in the token-health path | Critical | Treat as a product regression: capture the identity id and tenant, compare against the classification exclusion, raise a defect; do not page on credential grounds |
| `BuiltinIdentityPreflightTargetUnexpected` | A preflight for an agent type bound to a built-in identity returns a non-zero target list | Warning | Same diagnosis as above — misclassification, not a credential fault |

Do **not** add a token-expiry alert for built-in identities for the sake of symmetry with provider-backed identities; there is no state to alert on.

### 1.4 Dashboards

- Add a small **Built-in Identities** panel group to the Tenancy dashboard: per-tenant count vs limit, refusals over time, and agent types bound to built-in identities. Tenancy-gated like the rest of that dashboard.
- Caption the existing token-health / identity panels with "provider-backed identities only" so the counted scope is visible at a glance.
- The identity list's kind column and its quota strip are the operator's per-tenant view; no new platform dashboard is required beyond the above.

---

## 2. Logging

Identity lifecycle messages are ordinary Control Center application log lines in `backend/logs/control-center.log` (container stdout; Loki `{service="control-center"}`). They are **not** structured events and identity lifecycle changes are **not** written to the tenant audit table — the identity row itself (with `identity_kind`) is the durable record. The one audit exception is quota exhaustion, which writes a `quota_exhausted` tenant audit row from the HTTP 403 mapping.

### 2.1 Identity lifecycle and refusal log lines

| Message fragment (as emitted) | Level | Fields that matter | When |
|---|---|---|---|
| `Created built-in AgentIdentity <id> (<name>)` | INFO | identity id, name; the "built-in" wording is the only kind marker on the line | Built-in creation — no provider call, token or expiry |
| `Created AgentIdentity <id> (<name>)` | INFO | identity id, name | Provider-backed creation — unchanged |
| `Updated AgentIdentity <id>` | INFO | identity id | Name/status kind-aware update |
| `Retired AgentIdentity <id> (status=deprovisioned)` | INFO | identity id, `status=deprovisioned` | Idempotent retire; roles, agent-type references and history preserved, quota slot retained |
| `Deleted AgentIdentity <id> (name: <name>)` | INFO | identity id, name | Delete; quota slot released, name reusable |
| `Delete blocked: ...` (service) / `Cannot delete agent identity <id>: ...` (route) | ERROR | identity id, referencing agent-type id(s) and name(s) | Delete refused while an agent type still references the identity |
| `Token refresh refused (kind): ...` | INFO | refusal reason; identity id appears in the surrounding request | Refresh-token route called for a built-in identity (HTTP 400) |
| `Quota exhausted: tenant=<id> type=builtin_agent_identities used=<n> limit=<n>` | WARNING | tenant, quota type, used, limit | Built-in creation refused; HTTP 403 carries the structured payload |
| `Quota gate refused <METHOD> <path>: {...}` | WARNING | method, path, structured payload | Same refusal at the HTTP boundary (main exception handler), which also writes the `quota_exhausted` audit row |

Two points to hold when reading these lines:

- Retire/delete/update lines do **not** carry an `identity_kind` field. Use the `Created built-in AgentIdentity …` line or the row's `identity_kind` column to distinguish kinds; do not infer the kind from empty token columns.
- A save-time binding refusal logs nothing. There is no `agent_type.credential_requirement.refused` event today; the violating server, requirement, affected tools and remedy route are returned in the 422 response body and rendered in the UI.

Audit reconciliation is unchanged: execution records attribute the run to the session's identity id, which resolves to either kind with the same detail.

### 2.2 Diagnosing a save-time refusal without guessing

The refusal is returned to the client (HTTP 422) and shown in the agent-type save banner, not written to a log line:

- `error = credential_requirement_failed` — `message`, `identity_id`, an `errors[]` list naming each violating `server_name`/`server_slug`, `requirement = per_identity` and the affected `tools[]`, plus `provider_route` (`/system/identity-providers`).
- `error = identity_deprovisioned` — `message` and `identity_id`; the selected identity is retired and cannot be newly bound.

Both name which MCP server (or the session/tool behind it) is the blocker and offer the three remedies: choose a provider-backed identity, remove that server from the role/skill, or connect the tenant's provider and re-point. A refused save writes **no** agent-type row. Absence of a new/updated agent type is the expected outcome, not a failed write to investigate.

### 2.3 Sensitive data

No credentials are involved on the built-in path — no access token, refresh token, client secret, realm or OAuth client exists, so there is no new sensitive-data field to redact. The rule to hold is about **wording, not secrecy**: a save-time refusal or a token-operation refusal must be logged as a configuration/policy refusal, never phrased as `auth_failed`, `token_expired`, `401`, `reauth_required` or `credential_invalid`. Those phrasings imply a runtime authentication failure and will send an operator into the token-refresh runbooks for a condition that is expected product behaviour.

Search keywords: `Created built-in AgentIdentity`, `Retired AgentIdentity`, `Token refresh refused (kind)`, `Quota exhausted`, `credential_requirement_failed`, `identity_deprovisioned`, `builtin_agent_identities`.

---

## 3. Common Issues

### 3.1 "The agent runs, but tools that need my own credentials fail"

**Expected limitation.** A built-in identity holds no tokens, so no credential of the tenant's can be passed through to a tenant MCP server or third-party API. Platform-held credentials (server API keys, static session credentials) work normally; per-identity credentials do not.

**Resolve:** connect the tenant's own OIDC provider, create a provider-backed identity, and re-point the agent type to it. If the failing tool was *declared* platform-held, check the session's declared credential requirement (and any tool-level override) — a mis-declared session lets a per-identity server slip past the save-time guard and fail at run time; correct the declaration and re-save the agent type.

### 3.2 A binding was refused at save time (422)

Read the message in this order: (1) the `error` code — `credential_requirement_failed` for a per-identity-credential conflict, `identity_deprovisioned` for a retired identity — (2) which server/tool is named and the requirement it states (`per_identity`), (3) the remedies listed. Then choose one: bind a provider-backed identity, drop the server from the role or bound skill, or connect the tenant's provider and re-point. The refusal happens **before** any run — treat it as the product working as designed. The banner clears when the selected identity changes; no agent type was created or modified.

### 3.3 An identity shows "not applicable" for token health

**Correct, not a defect.** Built-in identities have no credentials, so no health state exists — the identity list shows no token chip and the identity detail renders credentials as "not applicable / never expires / no re-authentication" with no re-authorise/refresh actions. The **dashboard** does not show a "not applicable" row at all: built-in identities are excluded from its counts and itemised list entirely. Do not raise a ticket, do not attempt re-authorisation, and do not expect a token-expiry warning.

### 3.4 An identity cannot be deleted

`409` means an agent type still references it. Either **retire** it (always available: status becomes `deprovisioned`, history and role assignments retained, quota slot still consumed, no new binding allowed) or re-point the referencing agent types first and then delete (slot released, name reusable). Retiring is the safe choice for an identity with execution history worth keeping.

### 3.5 Quota reached on the free tier

Free-tier default is **5** built-in identities per tenant when multi-tenancy is enabled; with multi-tenancy disabled the quota check is inert (unlimited) like every other dimension. Deleting an unreferenced built-in identity releases a slot immediately (the count is derived live, not from a counter). The ways forward are: delete unused built-ins, connect the tenant's provider, or upgrade the license — exactly the three routes named in the refusal. Unrelated workspace actions are unaffected, so the tenant is never blocked from working while this is resolved.

A **licensed** tenant hitting a limit of 0 has an explicit `0` configured: the licence grants no built-in identities. A null licence value falls back to the tier's plan default (free 5 / team 25 / enterprise 100). Correct the value through the licence-assignment path, or edit the tier default in the platform tenants console, so the change is audited.

### 3.6 A tenant later connects their own IdP

Re-point each agent type to a provider-backed identity. Built-in identities are **not** migrated into the tenant's provider; they remain as internal historical principals so execution history still reconciles. Retired (`deprovisioned`) identities cannot be newly bound, and already-persisted bindings keep loading but should be re-pointed. There is no dual-provider runtime and no shared credential chain at any point. Validate the re-point by saving each agent type — a per-identity-credential server that was previously unreachable is now legitimately allowed, and any remaining conflict is refused at save time rather than at run time.

### 3.7 Identity list returns 500 after deploying this change

Migration not applied. The kind column, the additive quota-type enum value and the session credential-requirement column must be migrated before the routes will work; run the pending Alembic upgrade and restart Control Center so ORM metadata is reloaded.

---

## 4. Master Operations Update Instructions

| File under `docs/master/operations/` | What to add |
|---|---|
| `monitoring-metrics.md` | Under **Agent Identity**: `builtin_identity.count` (per tenant, live, all statuses), `builtin_identity.limit`, `builtin_identity.quota_refusals_total`, `builtin_identity.bound_agent_types`; note on the existing `token_status = 'refresh_failed'` row that it counts **provider-backed identities only** and that built-in identities carry no token status at all. Add the fourth quota dimension to the tenancy metrics entry in `monitoring-tenancy.md`'s table style. |
| `monitoring-alerts.md` | Add `BuiltinIdentityQuotaSaturation` (Warning), `BuiltinIdentityQuotaRefusalSpike` (Warning) and `BuiltinIdentityTokenHealthLeak` (Critical, defect guard) — the first two near the tenancy alerts, the third under Agent Runtime/identity. Add an explicit negative line: no token-expiry or re-authorisation alert applies to built-in identities. Extend `AgentIdentityRefreshFailed`'s condition text to scope it to `identity_kind = provider_backed`. |
| `monitoring-dashboards.md` | Add a **Built-in Identities** panel group to the Tenancy dashboard (count vs limit per tenant, refusals over time, agent types bound to built-in identities) and caption the token-health panels "provider-backed identities only — built-in identities are not counted or itemised". |
| `monitoring-tenancy.md` | Add the built-in identity count/limit and refusal rate to the tenancy metrics table with the `tenant_id` label, note that the count includes all statuses (retire retains, delete releases), that the check is inert when multi-tenancy is disabled, and that quota exhaustion is a tenant audit event, not a fail-closed rejection. Add the two quota alerts to the tenancy alert table. |
| `logging-agents.md` | Document the identity lifecycle **application log lines** (`Created built-in AgentIdentity …`, `Retired AgentIdentity … (status=deprovisioned)`, `Deleted AgentIdentity …`, `Delete blocked: …`, `Token refresh refused (kind): …`) rather than structured events; state that these lines do not carry an `identity_kind` field and that a save-time refusal is returned in the 422 response body, not logged. Note the wording rule from §2.3. State that a built-in run's execution log is indistinguishable in detail from a provider-backed run. |
| `logging-security.md` | Note under the multi-tenancy event section that the **`quota_exhausted`** tenant audit row carries the structured quota detail (including `quota_type = builtin_agent_identities`), while identity lifecycle changes are application-log only and are not written to the tenant audit table; cross-tenant containment is unchanged and no new surface is added. |
| `logging-platform.md` | Extend the tenant audit-row description to name the built-in identity quota dimension alongside the existing quota-exhaustion events. |
| `runbooks/builtin-agent-identity.md` (new) | New runbook, registered in the README runbook table, covering: evaluation identity cannot authenticate to an MCP server; refused binding at save time; structured quota refusal; delete blocked while referenced; post-provider re-point. Seed it with the entry below. |
| `runbooks/mcp-credential-error.md` | Add a first triage branch: identify the principal kind — if the agent type is bound to a built-in identity, the auth error is expected for per-identity servers and the fix is connect-the-provider, not credential repair. |
| `runbooks/certificate-security.md` | Scope the `AgentIdentityRefreshFailed` triage to provider-backed identities; state that a built-in identity has no token status and must not be sent through re-authorisation. |
| `README.md` | Add the dashboard row for **Built-in Identities**, the runbook row for `builtin-agent-identity.md` (trigger symptoms: form below), and a Quick Reference bullet: built-in identities have no token status by design — the token-health dashboard excludes them and the identity detail shows "not applicable", never "unknown"/"expired". |
| `monitoring.md` | Index the new panel group and the provider-backed-only caption note. |

### Runbook seed: "built-in identity cannot authenticate to an MCP server"

- **Symptom:** an MCP tool call fails with an authentication/authorisation error while the agent type is bound to a **built-in** identity; often on a third-party API or a tenant MCP server. Execution itself succeeds.
- **Meaning:** expected. Built-in identities hold no tokens and are deliberately excluded from pass-through authentication; only platform-held credentials are injected.
- **Confirm:** the identity's kind is `built_in`; the failing server's session declares `credential_requirement = per_identity` (or a tool override does); no `TokenHealthCheck` row and no token-refresh attempt/log line exist for that identity — all three confirm there was never a credential to send.
- **Resolve:** connect the tenant's own OIDC provider → create a provider-backed identity for that provider → assign the same role → re-point the agent type → re-save (a now-legitimate per-identity server is accepted; a genuine conflict is refused at save time). Retire the built-in identity afterwards if it is no longer needed; keep it if its history matters.
- **Do not:** attempt re-authorisation, refresh the token, or edit `token_status`. Those paths do not exist for this kind and the operations are refused by the service.
- **Escalate:** only if the server was declared `platform_held` and the failure persists after correcting the declaration — that indicates a mis-declared credential requirement rather than the intended limitation.
