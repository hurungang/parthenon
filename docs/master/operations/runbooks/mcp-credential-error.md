# Runbook: MCP Session Credential Errors

MCP tool calls fail because the credential the platform would send is unavailable, unreadable, or rejected. The first job is to classify the failure **before** changing anything: a protection failure, a genuine credential failure, an identity-kind limitation, or a session/route problem.

## Symptoms

- MCP tool calls fail with authentication errors directed at the external MCP server
- Control Center (MCP Hub component) logs contain a credential-decryption failure or `session not found`
- Agents invoking tools backed by the affected server get error responses or timeouts
- The issue is scoped to one MCP server or one named session rather than all servers

---

## 1. First Triage: Which Class?

| Question | If yes | Go to |
|---|---|---|
| Is the agent type bound to a **built-in** identity? | Built-in identities hold no tokens; per-identity credentials cannot be sent. Expected limitation, not credential damage | §2 |
| Is the failure a decrypt, unwrap, binding, or corruption error (a stored value cannot be read)? | **Protection failure.** Do not ask the tenant to re-enter credentials; escalate | §3 |
| Does the server/provider reject a credential that the platform successfully read and sent? | Genuine credential failure (revoked, expired, wrong scope) | §4 |
| Is the session missing, mis-mapped, or on the wrong tenant? | Session/route problem | §5 |

A protection failure is **not** an authorisation denial and must not be worked as one. Conversely, a revoked or expired credential is not a key problem — re-entering the credential is the correct fix there.

---

## 2. Built-in Identity Principal

| Symptom | Likely cause | Action |
|---|---|---|
| Run succeeds but a third-party/tool call on a per-identity server fails with an auth error | The identity kind is `built_in`: no token or provider credential exists to pass through | Verify the session or tool declares `credential_requirement = per_identity`; confirm no `TokenHealthCheck` row and no refresh attempt exists for the identity. Connect the tenant's provider, create a provider-backed identity, assign the role, re-point and re-save the agent type |
| Platform-held credential works but per-identity does not | Expected: only platform-held credentials (server API keys, static session credentials) are injected for built-ins | Same as above; do not attempt re-authorisation or token refresh |
| The server was declared platform-held but still fails | Mis-declared credential requirement let a per-identity server past the save-time guard | Correct the declaration and re-save; a genuine conflict is then refused at save time |

Full procedure: [builtin-agent-identity.md](builtin-agent-identity.md).

---

## 3. Protection Failure (Decrypt / Unwrap / Binding / Corruption)

| Symptom | Likely cause | Action |
|---|---|---|
| One session's credential cannot be decrypted; others work | The stored value was written under a different key generation, or the row is corrupt | Read tenant, location, key version and generation from `control-center.log`; check for a restore or a partial rotation. Escalate per [secret-protection-failure.md](secret-protection-failure.md) |
| Many sessions across servers fail at once | The external master key changed or was replaced without rotation, or a replica holds a different key | Treat as a key-custody incident; align the key set on every Control Center replica and restore the matching generation. Do not re-enter credentials to "fix" it |
| A binding (AAD) failure on one record | Ciphertext moved between rows, tenants, or columns, or a bad manual restore | Security incident: isolate, preserve evidence, restore the legitimate value. Never retry against another key |
| A protection failure appears right after tenant adoption | Adopted rows were not re-protected for the adopting tenant | Re-run backfill for the adopting tenant's locations and confirm coverage |

Terminology: **external master key (KEK)** is held by operators outside the database; each tenant has a **wrapped per-tenant data key (DEK)**. Control Center is the only service that holds key material or decrypts — Agent Runtime and Communication Hub never see a key, a data key, or an envelope. Replacing the key value without rotation is not a supported operation.

---

## 4. Genuine Credential Failure

| Symptom | Likely cause | Action |
|---|---|---|
| The upstream MCP server rejects the call with 401/403 and its own logs show the inbound request | Revoked, expired, or insufficiently scoped credential at the provider | Re-enter the credential for the affected session in the MCP Hub admin UI; Control Center protects the new value on write. Test with a tool call |
| OAuth-backed session stops refreshing | The provider reports the refresh token gone/revoked (`requires_reauth`) | Complete in-place re-authentication on the same session; transient network/5xx/rate-limit failures never set this flag and should be retried, not re-authenticated |
| Only one server fails; others authenticate | Credential or scope problem at that server | Check that server's own auth logs and credential rotation state; re-enter or rotate at the provider |

Test a tool call from the MCP Hub admin UI after re-entering credentials before assuming the issue is resolved.

---

## 5. Session Missing, Mis-mapped, or Cross-Tenant

| Symptom | Likely cause | Action |
|---|---|---|
| `session not found` for a named session | Session deleted after the agent configuration was created | Recreate the session and re-bind the agent type/role |
| The server logs show no inbound connection at all | Failure occurs before the outbound call — a lookup, tenant-binding, or protection problem on the platform side | Check the session's tenant binding and the protection triage in §3 |
| `tenant.api_key.mismatch` or a tenant-scoped denial in Communication Hub logs | Credential/session validated against a different tenant than the request context | Correct the caller's tenant addressing; do not loosen scoping. See [tenant-adoption-and-scope-denials.md](tenant-adoption-and-scope-denials.md) |
| Identity mapped to the session is retired/deprovisioned | Session references an identity that cannot be newly used | Re-point the session or agent type to an active identity and re-save |

---

## Notes

- Credential values are never logged — logs carry error indicators and identifiers only (tenant, location, key version, outcome), never the value.
- If several sessions across different servers fail simultaneously, suspect a key-generation problem before individual credential expiry (see §3); if exactly one server fails, suspect that server's credential (see §4).
- Cross-check a protection failure with the Secret Protection metrics and alerts; they separate one tenant's incident from a platform-wide key problem.
