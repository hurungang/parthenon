# Implementation Plan: expand-cc-assistant-tool-coverage

## Overview

Extend the registry-declared management family set from ten to twenty-eight so the Control Center Assistant covers the tenant-scoped Integrations, System and Tenant Admin surfaces under the existing permission-parity, preview-and-approve and no-delete machinery. The registry stays the single source of truth: one family-table shape change (verb subset + parent scope), eighteen new typed field declarations, dispatch handlers with four in-process side effects, two manifest submodules mirrored in both manifests, and instruction/knowledge text updates. No new service, no new screen, and no schema change.

## Task Checklist

### Phase 1 — Registry and family-model foundation

- [x] 1.1 — Reshape the family table into `_ManagementFamilySpec`
- [x] 1.2 — Verb-subset registration and read-only families
- [x] 1.3 — Add the non-destructive `revoke_<singular>` verb
- [x] 1.4 — Declare parent scope in the registry
- [x] 1.5 — Allocate stable UUIDs for the 18 new families and refresh registry invariants
- [x] 1.6 — Re-derive every registry consumer from the new family table

### Phase 2 — Typed field declarations and descriptions

- [x] 2.1 — Integrations fields: notification channel, recipient group, notification log
- [x] 2.2 — MCP fields: session and tool discovery
- [x] 2.3 — Agent integration fields: agent client and agent API key
- [x] 2.4 — System fields: user role, permission policy, system configuration, dashboard metrics, execution history
- [x] 2.5 — Decision-model fields: provider and availability
- [x] 2.6 — Tenant fields: setting, member, invitation, identity provider

### Phase 3 — CC dispatch handlers, serializers, validation and side effects

- [x] 3.1 — Register models, serializers and plural mappings for the 18 families
- [x] 3.2 — Extend list/get with read-only, parent-scoped and per-child permission filtering
- [x] 3.3 — Extend create/update with parent resolution and per-family field guards
- [x] 3.4 — Implement the `revoke_<singular>` dispatch handler
- [x] 3.5 — Wire the four owned side effects and quota refusals
- [x] 3.6 — Enforce the credential boundary and fail-closed resource handling

### Phase 4 — Manifest submodules, preset top-up and REST route adoption

- [x] 4.1 — Add `agent::clients` and `tenant::identity_providers` to the backend manifest
- [x] 4.2 — Mirror both submodules in the frontend manifest
- [x] 4.3 — Adopt the agent-client REST router onto `agent::clients`
- [x] 4.4 — Adopt the tenant identity-provider routes onto `tenant::identity_providers`
- [x] 4.5 — Top up existing preset roles at startup

### Phase 5 — Assistant seeder, knowledge and meta catalogue

- [x] 5.1 — Widen the assistant instruction digest and add the credential statement
- [x] 5.2 — Add knowledge entries for the 18 new families
- [x] 5.3 — Add the keyword filter to `list_management_tools`
- [x] 5.4 — Verify seeder idempotency and per-tenant mirror growth

### Phase 6 — Tests and verification

- [x] 6.1 — Registry and manifest unit tests
- [x] 6.2 — Dispatch, parity and permission tests
- [x] 6.3 — Side-effect and credential-boundary tests
- [x] 6.4 — Frontend mirror test updates
- [x] 6.5 — E2E real-backend variant and full verification

---

## Phase 1 — Registry and family-model foundation

### 1.1 — Reshape the family table into `_ManagementFamilySpec`

Replace the current 5-tuple `_MANAGEMENT_RESOURCES` rows with a frozen spec record carrying: singular name, plural name, resource type, create action, update action, registered verb subset, optional parent-scope descriptor, and a read-only flag. Keep the ten existing families' singular/plural names, resource types, actions, tool ids and parity pairs byte-identical — the reshape is declarative metadata only.

**Done when:** the ten existing families produce exactly the same tool names, `mcp_hub_id` values and `(resource_type, action)` parity pairs as before; `test_management_tool_permission_parity.py` existing assertions about the current 40 entries still hold for those families.

### 1.2 — Verb-subset registration and read-only families

Make `_register_management_tools` iterate each family's declared verb subset instead of always emitting create/update/list/get. Families may declare `create`, `update`, `list`, `get` (and the revoke verb from 1.3) in any combination. Read-only observation families declare `list`/`get` only, so no write tool exists for them at all. Declare the read-only set as a registry constant so dispatch and seeding can consult it.

**Done when:** a read-only family registers exactly two tools and `SystemToolRegistry.get("create_<read_only_singular>")` returns `None`; the family table contains no `delete` verb anywhere and the registration loop raises on an unknown verb.

### 1.3 — Add the non-destructive `revoke_<singular>` verb

Add `revoke_<singular>` to the verb vocabulary for exactly the three families whose REST surface exposes a revoke: agent API key, agent client (deactivation) and tenant invitation. The verb carries the family's write action (never a delete action) and is treated as a write for the applied-marker/exactly-once path.

**Done when:** `revoke_agent_api_key`, `revoke_agent_client` and `revoke_tenant_invitation` are registered with the correct parity pairs; no other family registers a revoke tool; `list_management_tools` surfaces them and the parity map contains them.

### 1.4 — Declare parent scope in the registry

Add an optional parent-scope descriptor to the family spec for: MCP session (parent: MCP server), decision model availability (parent: decision model provider), permission policy (parent: user role), tenant member and tenant invitation (parent: tenant). The descriptor names the parent family plus the arguments a child tool accepts to identify it, so dispatch can resolve it id-or-name inside the tenant before writing.

**Done when:** the registry exposes parent metadata for all five parent-scoped families and `None` for every other family; a unit assertion confirms the five declarations and that no parent-scoped family omits its parent reference.

### 1.5 — Allocate stable UUIDs for the 18 new families and refresh registry invariants

Extend the `_next_management_uuid` sequence for the added tools without reusing or reordering any deployed id: continue past the current counter, never emit the reserved meta ids (55–58), and never reassign an existing tool id. Update the registry invariant test that bounds management ids so the new range is covered.

**Done when:** every previously registered tool keeps its `mcp_hub_id`; every new tool id is unique and outside the reserved meta block; the registry invariant test passes with the widened bound.

### 1.6 — Re-derive every registry consumer from the new family table

Confirm and, where needed, adjust the derivations so the larger family set flows automatically: the parity map, the `cc` MCP hub entries, the management skill bindings, canonical name parsing, and the meta-tool catalogue. No consumer may hold its own list.

**Done when:** `get_parity_map()`, `get_management_tool_names()`, `get_cc_mcp_hub_entries()` and the seeder's binding set all reflect the 28 families with no code list duplicated outside the registry.

---

## Phase 2 — Typed field declarations and descriptions

### 2.1 — Integrations fields: notification channel, recipient group, notification log

Declare typed, described fields for the three notification families. Channels accept name, channel type, description, active flag and non-secret properties only — secret properties are excluded from the writable schema and reported as configured indicators. Recipient groups accept name, slug, description, active flag and channel→group additions (additive; removal is delete-shaped and not exposed). The notification log family is read-only with filter fields (status, channel, group, date range) and no writable fields.

**Done when:** create/update schemas for channel and group list exactly the writable fields with enum values; the log family has no create/update schema at all; the tool descriptions state which properties are secret-configured-only.

### 2.2 — MCP fields: session and tool discovery

Declare session fields: name, description, auth type (passthrough vs stored credential), credential requirement, identity or role binding, default-session designation, active flag — with credential material absent from the schema and omission on update preserving the stored value. Declare the tool-discovery family as read-only with parent server scoping and no credential fields.

**Done when:** the session schema rejects an undeclared field with a structured error, never lists a secret field, and states the passthrough-vs-stored-credential rule; the tool family registers list/get with a server reference field only.

### 2.3 — Agent integration fields: agent client and agent API key

Declare client fields: name, slug, bound agent type, key type, allowed origins, rate limit and rate-limit window, expiry, active state — credential rotation is not registered. Declare API key fields: name, bound agent identity and role, expiry; the key value is never a field, and revoke is the only state change.

**Done when:** client create/update descriptions enumerate origins and rate-limit semantics and state that the minted secret is delivered only by the existing UI; the API key family exposes create/list/get/revoke with no update and no secret field.

### 2.4 — System fields: user role, permission policy, system configuration, dashboard metrics, execution history

Declare role fields (name, description, policy statements) and parent-scoped policy fields (module, effect, actions, resources) resolved under their role. Declare the system-configuration family as an aggregate read plus per-child write: the three model children (assistant model, workspace authoring model, optimizer model) are writable, the conversation-turn TTL child is read-only here and writable through the tenant-setting family. Declare dashboard indicators and execution/session history as read-only with filter fields.

**Done when:** role/policy schemas enumerate the manifest actions accepted; the system-configuration schema marks the TTL child read-only and names the tenant-setting family for its update; the two observation families register list/get only.

### 2.5 — Decision-model fields: provider and availability

Declare provider fields: display name, vendor/provider type, base URL, credential (write-only, never echoed), per-vendor enabled flag, model list. Declare availability as a parent-scoped child of its provider with an enabled/disabled state and the manual/vendor-cascaded reason fields.

**Done when:** the provider schema states credential replacement preserves the stored value when omitted; availability registers update/list/get (no create) and resolves its provider id-or-name inside the tenant.

### 2.6 — Tenant fields: setting, member, invitation, identity provider

Declare the tenant-setting family as a single-row read plus update (keys and values including the conversation-turn TTL, no create). Declare member fields for role and status changes only (membership is created by invitation, not by the assistant). Declare invitation fields (email, tenant role, expiry) with the acceptance token withheld, plus revoke. Declare identity-provider fields: provider scope, provider type, display name, issuer URL, client id, public UI client id, scopes, default tenant role — client secret write-only and never echoed.

**Done when:** each schema states its create-vs-update applicability, no secret field is writable-and-readable, and the member family has no create verb.

---

## Phase 3 — CC dispatch handlers, serializers, validation and side effects

### 3.1 — Register models, serializers and plural mappings for the 18 families

Extend the dispatch-side resource tables (`_MODELS`, `_SERIALIZERS`, `_SINGULAR_TO_PLURAL`) with an entry per new family, and extend `_import_model` / `_eager_load_options` so detail reads load the relationships the list/detail screens show (counts, bindings, status indicators). Serializers must return ids, names, status and configured indicators only.

**Done when:** every new family is listable/gettable through dispatch without an "unknown management resource" error, and no serializer emits a secret, token, hash or ciphertext.

### 3.2 — Extend list/get with read-only, parent-scoped and per-child permission filtering

Teach the read paths to (a) apply parent-scope filters when a parent reference is supplied, (b) filter dashboard indicators and system-configuration children by the same per-domain permissions the screens use so a denied card reads as "permission denied" instead of a 403, and (c) keep every query tenant-scoped. Add explicit read-only family handling so no write path can reach them.

**Done when:** listing sessions for a server returns only that server's sessions; a dashboard answer for a partially-permitted user reports denied cards rather than failing; a write attempt against a read-only family fails closed with a structured error.

### 3.3 — Extend create/update with parent resolution and per-family field guards

Add a shared parent-resolution step that resolves the parent reference id-or-name inside the tenant before any child row is written — unknown parent → structured 404 with no partial write. Add per-family allowed-field sets for the new families so unknown fields are rejected with the accepted set named, and re-check the caller's permission for the exact `(resource_type, action)` pair at write time (never trusting the listing-time check).

**Done when:** a child create with a foreign or unknown parent writes nothing and returns 404; an unknown field returns a structured 400 naming the accepted set; a user whose permission was revoked between list and write is refused.

### 3.4 — Implement the `revoke_<singular>` dispatch handler

Route the revoke verb to idempotent state transitions: revoke an API key, deactivate an agent client, revoke a pending tenant invitation. Revoking an already-revoked/ non-pending record is a no-op success. The verb commits through the same applied-marker path as other writes so a replayed approval applies exactly once.

**Done when:** each of the three revoke tools transitions state and reports the new status; a repeated call succeeds without a second state change; no revoke path deletes a row.

### 3.5 — Wire the four owned side effects and quota refusals

Reuse the existing REST-side behaviour from dispatch: identity-provider writes trigger the OIDC provider registry hot-reload for the affected slot and fail before commit on an invalid discovery document; MCP session create/update performs the existing connection test and the passthrough/stored-credential validation; decision-model availability writes use the existing vendor catalogue enable/disable path with its manual/vendor-cascaded reasons; role, policy, member-role and invitation writes go through the existing services so permission-cache and membership invalidation and the users/agent-type quota gates still apply and still return the structured tier/limit/usage refusal.

**Done when:** an invalid issuer URL leaves no provider row; a passthrough session that declares per-identity credentials is refused with the REST wording; an exhausted user quota returns the structured refusal from an invitation create; a member role change takes effect without a restart.

### 3.6 — Enforce the credential boundary and fail-closed resource handling

Make the credential rule structural: no new family declares a secret field as readable, every credential-bearing family reports only configured indicators, omission on update preserves the stored value, and the assistant must state the UI delivery path before a credential-minting write. Unknown resource type, unknown verb and unknown tool all fail closed (404 / structured error) before any authorization shortcut.

**Done when:** every new family's create/update result contains no secret value; omitting a credential on update leaves the stored value intact; an unknown resource type in dispatch never reaches a permission check that could succeed.

---

## Phase 4 — Manifest submodules, preset top-up and REST route adoption

### 4.1 — Add `agent::clients` and `tenant::identity_providers` to the backend manifest

Add both resource types with `read` / `manage` actions to the backend manifest and to their module groups (`agent`, `tenant`). No new actions are added to any existing type.

**Done when:** `ResourceTypeManifest` has 31 entries and `MODULE_GROUPS` lists the two new submodules under their groups; the preset-vs-manifest validation passes.

### 4.2 — Mirror both submodules in the frontend manifest

Mirror both entries and their module-group membership in the frontend manifest, and update the mirror test's expected counts (namespaced types, agent submodules, tenant submodules).

**Done when:** the frontend mirror test passes with the new counts and every submodule appears in exactly one module group.

### 4.3 — Adopt the agent-client REST router onto `agent::clients`

Replace the bare `agent` `manage` guard on the agent-client routes with `agent::clients`: `read` for list/get, `manage` for create, update, status change, credential rotation and delete. Behaviour is unchanged for wildcard holders; the surface becomes grantable through the UI and describable in the manifest.

**Done when:** a tenant system-admin (post-top-up) can list and create clients; a read-only holder of `agent::clients` `read` gets 403 on create.

### 4.4 — Adopt the tenant identity-provider routes onto `tenant::identity_providers`

Guard the authenticated get-by-scope and the write routes (create, update, toggle, delete, and the two connection-test probe initiators) with `tenant::identity_providers` (`read` / `manage`), authenticating the caller first so an anonymous call is a clean 401. Preserve the public login-page discovery probe: the unauthenticated provider list stays public with no permission dependency, and the method-aware middleware bypass for that GET path stays intact, so sign-in discovery is not broken. Root-tenant providers on the platform route remain platform-gated.

**Done when:** an anonymous GET on the provider list still returns the masked list; an authenticated get-by-scope without `read` returns 403; a create without `manage` returns 403 while an authorized admin succeeds.

### 4.5 — Top up existing preset roles at startup

Change the startup sweep so it runs the idempotent per-resource statement top-up for **every** preset role, including roles that already exist — not only presets that are entirely missing. The top-up already skips statements that exist, so this is safe to run repeatedly. Without it, existing tenants' system-admin roles never gain the two new submodules.

**Done when:** on a database whose system-admin role was seeded before this change, a restart adds the two new statements; a second restart adds nothing; no schema migration is executed.

---

## Phase 5 — Assistant seeder, knowledge and meta catalogue

### 5.1 — Widen the assistant instruction digest and add the credential statement

Rewrite the assistant's system instruction and the management skill instructions to declare the wider remit (Agents, Integrations, System, Tenant Admin), name the read-only observation families as informational, refuse only platform-console, cross-tenant and destructive requests, and add the credential statement: the assistant never prints a secret and states the UI delivery path before a credential-minting write. Because both seeder branches compare the digest, a restart refreshes previously seeded rows.

**Done when:** a restart rewrites the seeded skill and agent-type instruction text for existing tenants; the text names the read-only families and the credential rule; the guardrail iteration budget is unchanged.

### 5.2 — Add knowledge entries for the 18 new families

Add platform-rule entries covering: notification channel/group semantics and secret indicators, MCP session binding and passthrough, agent client origins/rate limits and the UI-only secret, API key binding and revoke, role/policy authoring, tenant-scoped system configuration children, decision provider/model enablement, dashboard and history read-only statements, tenant settings/members/invitations and identity-provider configuration.

**Done when:** `search_assistant_knowledge` returns a relevant entry for a query per family group, and the corpus still contains no tenant data.

### 5.3 — Add the keyword filter to `list_management_tools`

Accept an optional keyword argument on the catalogue meta tool and filter by tool name, description noun, resource family and permission string, so a 28-family catalogue is not a linear payload every turn. The meta tool set itself stays constant.

**Done when:** a catalogue call with a family keyword returns only matching tools and their permissions; a call without a keyword still returns the full catalogue; the meta tool count and schema size budget are unchanged.

### 5.4 — Verify seeder idempotency and per-tenant mirror growth

Confirm the seeder needs no structural change: the `cc` entity, per-tenant tool mirrors and skill bindings enumerate from the registry, so the new families materialise automatically. Check the per-tenant row and binding counts grow as expected and that legacy `system____` retirement still works.

**Done when:** after a seeder run, each tenant has one mirrored row and one skill binding per registered `cc` tool, a re-run adds nothing, and no legacy `system____` management row remains.

---

## Phase 6 — Tests and verification

### 6.1 — Registry and manifest unit tests

Extend the registry tests for the spec record shape, verb subsets, read-only families, revoke verbs, parent declarations, byte-stable ids for the ten original families, and unique ids for the new ones. Extend the manifest tests for both new submodules and the updated counts.

**Done when:** `backend/tests/unit/test_management_mcp_tools.py`, `test_management_tool_permission_parity.py` and `test_resource_type_manifest.py` pass with the 28-family expectations.

### 6.2 — Dispatch, parity and permission tests

Add tests for parent-scoped resolution (unknown/foreign parent → 404, no partial write), per-family field guards, read-only family write refusal, revoke idempotency, fail-closed unknown resource, and read/write permission parity per family — including the corrected API-key read gate and the identity-provider read gate — plus parity re-check at write time after a permission change.

**Done when:** the parity test enumerates every family/verb pair correctly and a denied user gets 403 with no write for every new family.

### 6.3 — Side-effect and credential-boundary tests

Add tests asserting no serializer or tool result ever carries a secret/hash/ciphertext, that update omits-preserves stored credentials, that an invalid issuer URL fails before commit, that passthrough session validation mirrors REST, that availability writes cascade as before, and that invitation/member writes hit the quota refusal path.

**Done when:** the secret-boundary assertions cover all six credential-bearing families and each side effect has at least one passing test.

### 6.4 — Frontend mirror test updates

Update `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` for the new type and module-group counts and assert the two new submodules exist with `read` / `manage`.

**Done when:** `npx vitest run` passes for the mirror test.

**Verified:** `npx vitest run src/__tests__/ResourceTypeManifestMirror.test.ts` → 24/24 passing (1 file).

### 6.5 — E2E real-backend variant and full verification

Extend the control-center chatbot E2E suite with a real-backend variant that exercises at least one new write family and one read-only family end to end, plus an assistant-tool-coverage spec for revoke and a refusal case. Run the full verification: backend unit/integration suites, frontend vitest, the E2E variant, and confirm the running database is already at head (no migration pending).

**Done when:** all suites pass, the real-backend variant creates/reads through the real API, and `alembic current` shows no pending revision (this change adds none).

**Verified:**
- `e2e/tests/control-center-assistant-tool-coverage.spec.ts` (new — mocked UI journey + real-backend MCP suite) and the extended `e2e/tests/control-center-chatbot.real-backend.spec.ts` pass: 11/11 on the dev-server config, no skips.
- Live proofs: tool inventory carries the new families and no delete/remove verb; execution-history and dashboard-metrics reads answer; the notification channel write is idempotent and leaks no property value; the API-key lifecycle returns a one-time-delivery notice with no plaintext and revokes exactly once; delete/platform requests are refused in-band; a role-less root member receives zero tools.
- `alembic current` → `08cb23325fe1` (head) — no new revision in this change.

---

## Completion Checklist

- [x] All 28 families are registered with correct verb subsets and parity pairs
- [x] Read-only families expose no write verb at any layer
- [x] `revoke_<singular>` exists for exactly the three revoking surfaces and never deletes
- [x] Parent-scoped families resolve their parent id-or-name inside the tenant before writing
- [x] Every new family has a typed, described field declaration
- [x] No secret value appears in any tool result; omission preserves stored credentials
- [x] Both manifests carry `agent::clients` and `tenant::identity_providers`, mirrored in the frontend
- [x] Existing preset roles are topped up with the two new statements at startup
- [x] The agent-client and identity-provider REST routes are adopted without breaking wildcard holders or the public discovery probe
- [x] Assistant instructions and knowledge describe the wider remit, the read-only families and the credential rule
- [x] `list_management_tools` supports a keyword filter
- [x] Backend unit/integration, frontend vitest and E2E (including one real-backend variant) pass
- [x] No Alembic migration is required or added
