# Runbook: Built-in Agent Identity

Triage for the built-in identity kind on the agent principal. Built-in identities hold no tokens and no provider credentials: their operational surface is a **quota dimension**, a **deliberate exclusion from token health**, and a **save-time refusal** that must not be mistaken for a runtime authentication failure.

Scope: applies while Control Center is on the build with the `identity_kind` column. When multi-tenancy is disabled, every quota check is inert (unlimited) — as for the other dimensions.

## Ground rules

- A built-in identity has no access token, refresh token, client secret, realm, or OAuth client. There is nothing to refresh or re-authorise; those operations are refused by the service.
- A save-time refusal writes **no** agent-type row. Absence of a new/updated agent type is the expected outcome, not a failed write.
- A refusal is a configuration/policy event, not `auth_failed`, `token_expired`, `401`, or `credential_invalid`. Do not enter the token-refresh runbooks on the basis of a refusal.
- Built-in identities are **not** migrated into a tenant's later-connected provider; they remain internal historical principals so execution history still reconciles.

---

## 1. Symptom → Cause → Action

| Symptom | Likely cause | Action |
|---|---|---|
| An MCP tool call fails with an auth/authorisation error while the agent type is bound to a built-in identity; the run itself succeeds | Expected limitation: the server or a tool requires **per-identity** credentials, and a built-in identity has none; only platform-held credentials can be injected | Connect the tenant's own OIDC provider, create a provider-backed identity, assign the same role, re-point the agent type, re-save. If the server was declared platform-held, correct the mis-declaration first (§2) |
| Agent-type save returns 422 `credential_requirement_failed` | A bound server/session (or a tool override) requires per-identity credentials and the selected identity is built-in | Read the named server, requirement and affected tools in the response; choose one remedy: bind a provider-backed identity, remove that server from the role/bound skill, or connect the tenant's provider and re-point |
| Agent-type save returns 422 `identity_deprovisioned` | The selected identity is retired and cannot be newly bound | Choose an active identity of either kind (subject to §2), then re-save |
| Agent-type creation/update returns 403 with a structured quota payload (`quota_type = builtin_agent_identities`) | The tenant reached its resolved built-in identity limit | See §3 — confirm whether the limit is a tenant override or the plan default before answering |
| Identity list returns 500 after deploying a release containing the identity-kind migration | Pending migration not applied (kind column, additive quota-type enum value, session credential-requirement column) | Apply the pending Alembic upgrade and restart Control Center so ORM metadata reloads |
| Delete returns 409 | An agent type still references the identity | Retire it (keeps roles, references and history; slot retained) or re-point the referencing agent types first and then delete (slot released, name reusable) |
| Identity shows no token chip / "not applicable" for token health | Correct by design: built-in identities have no credentials and no health state | Do not raise a ticket, do not attempt re-authorisation; see §4 |
| Dashboard token-health count looks lower than the identity list | The totals count **provider-backed identities only**; built-ins are excluded from counts and itemised lists | Confirm the panel caption reads "provider-backed identities only" — this is expected, not a missing row |
| A built-in identity appears in token-health counts, as `unknown`/`expired`, or as a `TokenHealthCheck` target | Implementation regression in the classification/target-selection path | Capture identity id and tenant, raise a defect. Do **not** open a credential incident or page the provider team |

---

## 2. Save-Time Binding Refusal (422)

The refusal is returned to the client and shown in the agent-type save banner; it is **not** written to a log line.

| `error` code | What it means | What the body names |
|---|---|---|
| `credential_requirement_failed` | A per-identity-credential server conflicts with the built-in identity | `message`, `identity_id`, an `errors[]` list of violating `server_name`/`server_slug`, `requirement = per_identity`, affected `tools[]`, and the provider route |
| `identity_deprovisioned` | The selected identity is retired | `message`, `identity_id` |

Read the message in order: (1) the error code, (2) which server/tool is named and the requirement it states, (3) the remedies. Then choose one: bind a provider-backed identity, drop the server from the role or bound skill, or connect the tenant's provider and re-point. The banner clears when the selected identity changes.

If the failing tool was *declared* platform-held, a mis-declared session (or tool-level override) can let a per-identity server slip past the save-time guard and fail at run time — correct the declaration and re-save.

---

## 3. Structured Quota Refusal — Override or Plan Default?

The 403 payload carries the quota dimension, the tenant's tier, the effective limit, the current usage, and the upgrade path. **The built-in identity limit may legitimately be `0`** (an explicit "none"); the other dimensions must be at least 1.

Plan limits resolve as **explicit tenant licence value → tier plan default**. To say where a limit came from:

| Observation | Interpretation | Action |
|---|---|---|
| Tenant's licence value **differs** from the current plan default for its tier | Tenant override (a contract exception) | Do not change the plan default to fix this tenant. Adjust the tenant licence (audited) or agree the upgrade |
| Tenant's licence value **equals** the current plan default | Consistent with the plan — likely seeded from the default, or set deliberately to the same number | The refusal is the plan working as intended; offer the upgrade, connect-your-provider, or delete unused built-ins |
| Licence dimension has **no value** | Falls back to the tier plan default (free 5 / team 25 / enterprise 100 for built-in identities) | Confirm the tier, then correct the missing value if the fallback is wrong |
| Limit is `0` | Explicit "no built-in identities" grant | Correct the licence through the audit path if it is wrong; do not assume it is a bug |
| A limit rose right after the tier-defaults deploy, with no operator edit | The migration raised active licences below their tier default up to that default (never lowered) | Expected alignment; cite it when the change is questioned |

Operational notes:

- The tenant console usage summary shows the **effective limit** (and includes built-in identities); compare it with the tenant licence dialog and the per-tier plan-defaults editor to name the source without guessing.
- The count is derived live from records and includes **all statuses** — retire keeps the quota slot, only delete releases it. An unreferenced delete frees a slot immediately (no counter to wait on).
- **Editing a tier default never rewrites existing tenant licences**; it affects tenants created afterwards and dimensions a licence does not override. Plan-default edits are recorded as platform-settings audit events (`platform_setting_updated`).
- The refusal blocks **only** identity creation; agent-type create, user invite, and execution submission still succeed. A tenant is never blocked from working while this is resolved.
- With multi-tenancy disabled the check does not apply and there is no refusal.
- Refusal trend is a commercial signal. A refusal spike above one tenant's own baseline can mean an automated client retrying in a loop — confirm the structured 403 reached the client rather than a generic error.

---

## 4. Token Health Says "Not Applicable"

**Correct, not a defect.** Built-in identities hold no tokens, so:

- No token chip is shown on the identity list; the detail renders credentials as "not applicable / never expires / no re-authentication", with no re-authorise or refresh actions.
- The dashboard summary neither counts nor itemises them — there is no "not applicable" row.
- Preflight for an agent type bound to a built-in identity returns an empty credential-target list and writes no `TokenHealthCheck` row.
- No `identity.token_*` events are emitted for this kind.

Do not raise a ticket, re-authorise, refresh the token, or edit `token_status`. Provider-backed behaviour (`healthy` / `expiring within 7 days` / `expired`, re-authorisation, the refresh-failure alert) is unchanged and applies only to `identity_kind = provider_backed`.

---

## 5. Transitioning a Tenant to Its Own Provider

1. Connect the tenant's own OIDC provider and create a provider-backed identity for that provider.
2. Assign the same role to the new identity.
3. Re-point each agent type that was using the built-in identity, and re-save it. A previously unreachable per-identity server is now legitimately allowed; a genuine conflict is refused at save time rather than at run time.
4. Retire the built-in identity afterwards if it is no longer needed, or keep it if its execution history matters. Retired identities cannot be newly bound.
5. Confirm no dual-provider runtime and no shared credential chain exists at any point — each tenant uses only its own provider.

---

## 6. Operational Signals

| Signal | What to check |
|---|---|
| `BuiltinIdentityQuotaSaturation` | Per-tenant count equals its resolved limit for > 24 h — commercial/onboarding follow-up, not an incident |
| `BuiltinIdentityQuotaRefusalSpike` | Refusals above the tenant's own baseline over 1 h — confirm the structured 403 reached the client and check for a retrying automated client |
| `BuiltinIdentityTokenHealthLeak` | **Critical defect guard** — any built-in identity counted, itemised, or audited in token health. Raise a defect, do not page on credential grounds |
| `BuiltinIdentityPreflightTargetUnexpected` | A preflight returns a non-zero target list for a built-in-bound agent type — misclassification, raise a defect |
| Agent types bound to built-ins | Should trend down after the tenant connects its provider; the population to re-point |

Log keywords (Control Center, `backend/logs/control-center.log`): `Created built-in AgentIdentity`, `Retired AgentIdentity`, `Deleted AgentIdentity`, `Delete blocked`, `Token refresh refused (kind)`, `Quota exhausted`, `Quota gate refused`. Save-time refusals are in the 422 response body only. See [../logging-agents.md](../logging-agents.md) under Agent Identity Lifecycle and Refusal Log Lines.

---

## Related

- [mcp-credential-error.md](mcp-credential-error.md) — first triage branch identifies the principal kind before credential repair.
- [certificate-security.md](certificate-security.md) — token-refresh triage is scoped to provider-backed identities.
- [../monitoring-tenancy.md](../monitoring-tenancy.md) — quota metrics, plan-limit resolution, and alerts.
- [../monitoring-alerts.md](../monitoring-alerts.md) — Built-in Agent Identity Alerts.
