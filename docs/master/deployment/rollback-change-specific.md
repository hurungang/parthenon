# Rollback — Capability Procedures

Rollback procedures for Parthenon deployments, organised by **capability** rather than by the release that introduced it. Each capability page is stable across releases: new rollback procedures are added inside the relevant page, and a retired change never leaves a stale section behind. The filename is retained so existing cross-references and archived change records keep resolving; the content is capability-based.

The general seven-step rollback procedure (identify failure point → stop failed services → restore database state → revert environment → redeploy previous images → validate → post-mortem) lives in [rollback.md](rollback.md). Execute its **Steps 1–2** before any capability procedure, and its **Steps 6–7** after.

---

## Capability Modules

| Capability | Page | Covers |
|------------|------|--------|
| Identity and access | [rollback/identity-and-access.md](rollback/identity-and-access.md) | Startup validation vs provisioning, identity-provider configuration, permission resource-type naming, service-to-service access policy |
| Secret protection | [rollback/secret-protection.md](rollback/secret-protection.md) | External master key, wrapped per-tenant data keys, envelope encryption, phased rollback and the point of no return |
| Tenancy and licensing | [rollback/tenancy-and-licensing.md](rollback/tenancy-and-licensing.md) | Multi-tenancy switch and data, strict tenant isolation, built-in agent identities, licence tier defaults |
| Agent runtime and execution | [rollback/agent-runtime-and-execution.md](rollback/agent-runtime-and-execution.md) | Runtime gateway, execution guardrails, durable conversational activity and resumable turns |
| MCP and integrations | [rollback/mcp-and-integrations.md](rollback/mcp-and-integrations.md) | API-key authentication for external MCP clients, key management, usage auditing |
| Platform account lifecycle | [rollback/platform-account-lifecycle.md](rollback/platform-account-lifecycle.md) | Platform email integration, email verification and registration gates, self-service password reset and change |

There is no standalone UI rollback page: the Web UI ships and rolls back with the backend capability that changed its contract. Roll the UI back **after** Control Center, never ahead of it, whenever the API response shape is part of the rollback.

---

## Shared Rules

- **Database downgrades are destructive.** Confirm the pre-deployment PostgreSQL backup and the recorded Alembic revision before downgrading, and export any data the downgrade drops.
- **Code-only first.** Most capabilities are additive: leave the schema in place and redeploy the previous images. Downgrade only when the schema itself must be removed.
- **Only Control Center touches the database.** Never grant Agent Runtime or Communication Hub database access, credentials, or a workaround route during a rollback.
- **Keep certificate validation, signed internal headers, and deny-event telemetry enabled** throughout any rollback.
- **Secret envelopes are not reversible.** Once a value has been converted, a pre-change build cannot read it. See [secret protection](rollback/secret-protection.md) before rolling back any Control Center build that writes envelopes.

---

## Historical Change Index

Release names are recorded here only so older deployment records and archived change folders can be mapped to the current capability page. They are annotations, not the document structure.

| Historical change name | Current procedure |
|------------------------|-------------------|
| `implement-agent-runtime-with-gateway` | [Runtime and gateway](rollback/agent-runtime-and-execution.md#agent-runtime-and-gateway) |
| `service-segregation-security-audit` | [Service-to-service access policy](rollback/identity-and-access.md#service-to-service-access-policy) |
| `add-agent-execution-guardrails` | [Execution guardrails](rollback/agent-runtime-and-execution.md#execution-guardrails) |
| `api-key-mcp-hub-access` | [MCP and integrations](rollback/mcp-and-integrations.md) |
| `production-ready-configuration` | [Startup validation and configuration sources](rollback/identity-and-access.md#startup-validation-and-configuration-sources) |
| `namespace-resource-types` | [Resource type namespacing](rollback/identity-and-access.md#resource-type-namespacing) |
| `refine-oidc-integration` | [Identity provider configuration](rollback/identity-and-access.md#identity-provider-configuration) |
| `multi-tenant-support` | [Multi-tenancy](rollback/tenancy-and-licensing.md#multi-tenancy) |
| `strict-tenant-isolation` | [Strict tenant isolation](rollback/tenancy-and-licensing.md#strict-tenant-isolation) |
| `encrypt-tenant-secrets` | [Secret protection](rollback/secret-protection.md) |
| `builtin-agent-identities` | [Built-in agent identities](rollback/tenancy-and-licensing.md#built-in-agent-identities) |
| `license-tier-defaults` | [Licence tier defaults](rollback/tenancy-and-licensing.md#licence-tier-defaults) |
| `persistent-agent-activity-state` | [Conversational turn durability](rollback/agent-runtime-and-execution.md#conversational-turn-durability) |
| `resumable-agent-turn-persistence` | [Conversational turn durability](rollback/agent-runtime-and-execution.md#conversational-turn-durability) |
| `platform-email-integration` | [Platform email integration](rollback/platform-account-lifecycle.md#platform-email-integration) |
| `platform-user-password-reset` | [Platform user password reset and change](rollback/platform-account-lifecycle.md#platform-user-password-reset-and-change) |

---

> **Secret-protection warning:** once any secret has been written or upgraded as a tenant-bound envelope, the previous build cannot read it and there is no plaintext fallback. Loss of the external master key makes every envelope-protected secret **unrecoverable by design** — restore the key from custody first and never substitute a placeholder, attempt brute force, or disable key validation to get running.

Use the general procedure in [rollback.md](rollback.md) first (Steps 1–7), then the capability page that owns the failing behaviour.
