# Test Plan: Expand Control Center Assistant Coverage to Integrations, System and Tenant Admin

**Change:** `expand-cc-assistant-tool-coverage` (18 new management families, 10 → 28)
**Scope of testing:** registry declarations, dispatch/validation behaviour, manifest mirror, preset-role top-up, REST route adoption, seeded assistant content, and end-to-end conversation flows.
**Schema impact:** none — no ORM change, no Alembic revision. Verification is limited to confirming the database already reports no pending revision, plus proving the runtime top-up/seeding is idempotent.

---

## 1. Test Strategy

| Layer | Approach | Real vs mocked | Why |
|---|---|---|---|
| **Unit** | Registry spec shape, verb subsets, read-only families, revoke verbs, parent declarations, id stability, parity map, typed field schemas, payload validator guards, seeder/knowledge derivation, preset top-up logic, manifest constants | Pure in-process; no DB for registry/validator/seeder logic; SQLite/in-memory session for handler-shaped units | The registry is the single source of truth — most defects are declaration drift, which unit tests catch cheaply |
| **Integration** | Dispatch through the real CC handlers (`/internal/management-tools/...`), full-field parity per family, revoke lifecycle, exactly-once applied marker, side effects, credential boundary, namespace permission evaluation | Real handlers against SQLite for handler behaviour; **real PostgreSQL** for namespace/wildcard permission evaluation | Proves the assistant can never exceed what the REST route grants, and that parent resolution/404 semantics hold inside one transaction |
| **E2E** | Chat surface flows through Communication Hub + Agent Runtime + Control Center; mocked variants via `page.route()` for speed, plus at least one **real-backend** variant | One real-backend spec per critical flow; mocked specs for preview/approval, refusal and catalogue breadth | Catches wiring gaps (tool projection, resolve payload, meta catalogue) that no unit test sees |
| **Manual** | Exploratory walkthrough of one family per module group; credential-boundary eyeball check; restart-twice check on an existing tenant | Real stack | Verifies instruction quality, refusal wording and the "no secret in transcript" property, which are behavioural not structural |

**Guiding rules**

- The parity target is the **web UI at implementation time**; every assistant assertion is cross-checked against the REST `require_permission` pair, not against a hand-written expectation.
- No test may assert the absence of a `delete` path by inspecting a negative branch only — the registry, dispatch verb set and the tool inventory are each asserted to contain no delete verb.
- Restart behaviour is tested explicitly (twice), because the change's only data-adjacent write is a startup sweep.

---

## 2. Coverage Areas

| Area | Why critical | Level |
|---|---|---|
| Family table → 28 families with per-family verb subsets | A wrong verb set registers a write path that should not exist (or omits revoke) | Unit |
| Tool id stability and no reserved-meta collision | Reassigning a deployed `mcp_hub_id` breaks per-tenant mirrored rows and existing grants | Unit |
| Parity map: one `(resource_type, action)` per family/verb | The core security property — assistant must never be looser than REST | Unit + Integration |
| Read-only observation families (log, MCP tool, dashboard, history) | A registered write verb on a read-only family is an unguarded mutation path | Unit + Integration + E2E |
| `revoke_<singular>` for exactly three surfaces, never delete | Destructive capability must not appear anywhere in the vocabulary | Unit + Integration + E2E |
| Parent-scoped resolution (session→server, availability→provider, policy→role, member/invitation→tenant) | Foreign/unknown parent must 404 with **no partial write**, or cross-tenant writes become possible | Unit + Integration |
| Typed field declarations vs UI form field sets | Undeclared fields make the assistant guess; dropped fields silently break parity | Unit + Integration |
| Credential boundary across six credential-bearing families | Zero plaintext secret in any result or transcript is a stated business goal | Unit + Integration + E2E + Manual |
| Side effects (IdP reload, session connection test, catalogue cascade, invalidation, quota) | Dispatch bypasses the REST route, so side effects must be re-wired, not inherited | Integration |
| Manifest submodules (backend + frontend mirror) | Unknown resource types are denied before policy lookup → whole-feature 403 | Unit + Frontend |
| Startup preset-role top-up | Without it, existing tenant system-admins are 403 on the two adopted REST routes | Unit + Manual |
| REST route adoption for agent clients and tenant IdPs | Adopting a type can over- or under-gate an existing surface, including the public login probe | Unit (route dependency assertions) + Reference E2E |
| Seeder digest refresh, mirror/binding growth | Stale instruction text means the assistant still declines in-scope requests | Unit + Integration |
| `list_management_tools` keyword filter | 28 families is a linear payload per turn without it | Integration |
| Regression of the ten existing families | The change must be additive only | Unit + Integration + E2E |

---

## 3. Critical Scenarios

### Phase 1 — Registry and family-model foundation

- **S1** WHEN the registry is enumerated THEN exactly 28 management families exist, each read-only family registers exactly `list` + `get`, and no create/update tool exists for it.
- **S2** WHEN the ten pre-existing families are compared with their pre-change baseline THEN tool names, `mcp_hub_id` values and `(resource_type, action)` pairs are byte-identical.
- **S3** WHEN every registered management tool name is inspected THEN none contains a delete verb, and an unknown verb in the family table raises at registration time.
- **S4** WHEN revoke tools are enumerated THEN exactly `revoke_agent_api_key`, `revoke_agent_client` and `revoke_tenant_invitation` exist, each carrying the family's write action and appearing in the parity map.
- **S5** WHEN parent metadata is inspected THEN exactly five families declare a parent descriptor (session, availability, policy, member, invitation) and every other family declares none.
- **S6** WHEN all registry consumers are re-derived THEN the parity map, `cc` hub entries, skill bindings, canonical-name parsing and meta catalogue all reflect 28 families, and no consumer holds its own family list.

### Phase 2 — Typed field declarations

- **S7** WHEN any new family's create/update schema is fetched THEN every field the corresponding UI form edits is declared with type, enum values and description, and no secret field is readable.
- **S8** WHEN a notification channel or recipient group schema is inspected THEN secret channel properties are absent from the writable set and described as configured-only, and group channel assignment is additive with no removal field.
- **S9** WHEN an MCP session schema is inspected THEN no credential field is exposed, the passthrough-vs-stored-credential rule is stated, and omitting the credential on update preserves the stored value.
- **S10** WHEN the agent API key schema is inspected THEN create/list/get/revoke are present, no update verb exists, and no key-value field exists anywhere in the schema.
- **S11** WHEN the system-configuration schema is inspected THEN the three model children are writable and the conversation-turn TTL child is read-only and names the tenant-setting family as its write path.
- **S12** WHEN the four observation families are inspected THEN each declares only list/get with filter fields and zero writable fields.
- **S13** WHEN the tenant member and invitation schemas are inspected THEN member has no create verb, invitation withholds the acceptance token, and neither accepts a tenant argument.
- **S14** WHEN the decision-model availability schema is inspected THEN it declares update/list/get only (no create) and a provider parent reference.

### Phase 3 — Dispatch, validation and side effects

- **S15** WHEN a child create/update supplies a parent reference by id or by name that resolves inside the tenant THEN the write succeeds and the child row is bound to that parent.
- **S16** WHEN a child create/update supplies an unknown or foreign-tenant parent THEN the call returns the structured `reference_not_found` 404 with an actionable message, no child row is persisted, and no applied marker is claimed.
- **S17** WHEN a write supplies an undeclared `data` field THEN the call returns a structured 400 naming the accepted set and nothing is written.
- **S18** WHEN `revoke_*` is invoked on an active key, active client or pending invitation THEN the state transitions and the resulting status is reported — an agent client moves to the PERMANENT `revoked` status (reversible deactivation is `update_agent_client` with `status=active|inactive`), and a non-pending invitation is a no-op success; a repeat call succeeds with no second state change; no row is ever deleted.
- **S19** WHEN the caller's permission is revoked between the list call and the write approval THEN the write is refused naming the parity pair, and nothing is written.
- **S20** WHEN a write-shaped request is aimed at a read-only family THEN it fails closed with the structured 404 (`error: read_only_resource`) before any authorization or handler runs, so no code path reaches a mutation.
- **S21** WHEN a user lacking a dashboard domain permission asks for metrics THEN denied indicators read "permission denied" per card instead of failing the answer; system-configuration children filter identically.
- **S22** WHEN an identity-provider write carries an invalid discovery document THEN the write fails before commit and no provider row is stored; a valid write reloads the affected slot without a restart.
- **S23** WHEN an MCP session declares per-identity credentials while set to passthrough THEN the write is refused with the REST wording (and a stored-credential session cannot declare per-identity credentials); the connection test result is reported informationally — it never blocks the write.
- **S24** WHEN decision-model availability is enabled or disabled conversationally THEN the vendor catalogue path applies and manual/vendor-cascaded reasons match the REST result.
- **S25** WHEN an invitation create or member role change exceeds the users quota THEN the structured tier/limit/usage refusal is returned and nothing is written; an authorized role change takes effect without a restart.
- **S26** WHEN any new family's create/update/list/get result is inspected THEN no secret, token, hash or ciphertext appears; credential families return configured indicators only; omission on update leaves the stored value intact.
- **S27** WHEN an unknown resource type or unknown verb reaches dispatch THEN it fails closed before any permission check that could succeed.

### Phase 4 — Manifest, preset top-up and REST route adoption

- **S28** WHEN the backend manifest is inspected THEN it declares 31 resource types, lists `agent::clients` and `tenant::identity_providers` (`read`/`manage`) under their module groups, adds no action to an existing type, and passes preset-vs-manifest validation.
- **S29** WHEN the frontend manifest mirror is compared with the backend THEN both submodules and their module-group membership match, and mirror counts for namespaced types and per-group submodules agree.
- **S30** WHEN the startup sweep runs on a tenant whose system-admin preset role predates this change THEN that existing role gains both new per-resource statements, and a tenant system-admin can list/create agent clients and read tenant identity providers afterwards.
- **S31** WHEN the startup sweep runs a second time THEN no statements, tool mirror rows or bindings are added, and a `*::*` holder's access is unchanged throughout.
- **S32** WHEN a holder of `agent::clients` `read` only calls the client create, update, status, credential-rotation or delete routes THEN 403 on every one, while list/get succeed; an authorized `manage` holder succeeds with unchanged request/response shapes, and a bare-`agent` `manage` grant no longer authorises the surface.
- **S33** WHEN an anonymous request hits the login-page provider discovery probe THEN the masked list is still returned and the probe carries no permission dependency; an authenticated get-by-scope without `tenant::identity_providers` `read` gets 403; a write (create/update/toggle/delete) or a probe initiator (`POST …/test`, `POST …/test-login`) without `manage` gets 403.

### Phase 5 — Seeder, knowledge and meta catalogue

- **S34** WHEN the seeder runs for an existing tenant after the change THEN the instruction digest refreshes both the skill and assistant agent-type text — naming the wider remit, the read-only families and the credential rule — and the guardrail iteration budget is unchanged.
- **S35** WHEN the seeder runs THEN each tenant gains one mirrored `cc` tool row and one skill binding per registered management tool, and a re-run adds nothing.
- **S36** WHEN the assistant answers a question in each new family group THEN knowledge search returns a relevant platform-rule entry, and no tenant data appears in the corpus.
- **S37** WHEN `list_management_tools` is called with a family keyword THEN only matching tools and their permissions return; without a keyword the full catalogue returns; the meta tool count and schema budget are unchanged.

### Phase 6 — Verification and regression

- **S38** WHEN the real-backend E2E variant runs THEN one new write family completes create → re-create (idempotent) → read-back against real persistence, and one read-only family (execution history and dashboard metrics) answers from real data; the preview → approve journey itself is exercised by the mocked-transport E2E and the approval tests.
- **S39** WHEN the ten pre-existing families are exercised THEN coverage, preview/approval experience, permission behaviour and audit output are unchanged.
- **S40** WHEN a preview on a new family is rejected or expires THEN nothing is written; a duplicated approval applies the change exactly once, including across a restart or instance hand-off.
- **S41** WHEN the schema and startup state are inspected THEN no new Alembic revision exists, the ORM model set is unchanged, and repeated startup top-up plus seeding produces no drift.

---

## 4. Edge Cases & Risks

| # | Edge case / risk | Failure it would hide | Guarded by |
|---|---|---|---|
| R1 | Seeded-tool growth (10 → 28, ~110 rows/tenant) and per-tenant mirroring | A family registered but never mirrored/bound → assistant cannot see it in some tenants only | S6, S35 |
| R2 | Idempotent restart (sweep + seeder + digest refresh) | Duplicate mirror rows, duplicate bindings, or statements appended on every boot | S31, S35, S41 |
| R3 | Permission revoked between list and write | List-time authorization treated as sufficient → write with a stale grant | S19 |
| R4 | Parent deleted, or a foreign-tenant parent id | Child written into a dangling/other-tenant parent, or partial write before the 404 | S16 |
| R5 | Quota refusal on invitation/member writes | Over-limit row written because the REST quota gate was skipped in dispatch | S25 |
| R6 | Public IdP discovery probe regression | Login page loses provider discovery because the adopted `read` gate swallowed the anonymous GET | S33 |
| R7 | Wildcard vs explicit grants (`integration::*`, `system::*`, `tenant::*`, bare `agent`, `*::*`) | New submodules reachable only by `*::*` holders, or bare-`agent` holders keeping accidental access to clients | S28, S30, S32 |
| R8 | Read-only family write attempt | A write branch reachable via a hand-crafted tool name or meta wrapper | S20, S27 |
| R9 | Revoke idempotency and never-delete | Second revoke erroring, or a revoke implemented as a delete/hard status purge | S18 |
| R10 | Secret omission preserving stored value | Partial update zeroing an encrypted credential because the field was "absent" | S9, S26 |
| R11 | Partial-credential exposure via read paths | Serializer leaking `has_secret` ciphertext, last-4, or a token hash | S26 |
| R12 | Undeclared field → assistant guess | Silent approximation of a UI-only field, breaking "nothing silently dropped" | S7, S17 |
| R13 | Exactly-once on replayed approval / crash retry | Double write of a revoke or a create after resume | S40 |
| R14 | Pre-existing gaps flagged, not widened | Model-configuration `api_key` write-only field (legacy) or `system::system_config` declared-but-unconsulted being mistaken for new behaviour | S11, S39 |
| R15 | Multi-tenancy disabled (root-tenant-only) | Tenant-admin families resolving a non-root tenant that should not exist | S13, S30 |
| R16 | Reserved meta UUID block collision | New family allocation stealing a meta tool id → meta tools break for all tenants | S2 |
| R17 | Catalogue payload growth without filter | Assistant context/turn cost rising with family count | S37 |
| R18 | `resolve` authorization fan-out per session | Session creation failing only for large permission sets | S6, S38 |

---

## 5. Acceptance Criteria Checklist

Maps 1:1 to the PRD. Each item is verified by the scenarios noted in parentheses.

**Scope & Boundaries**

- [x] AC-1 Assistant performs create/read/update for the listed surfaces and declines everything else with a clear explanation (S1, S6, S39)
- [x] AC-2 Read-only surfaces stay read-only — dashboard, execution/session history and delivery logs answerable but never altered (S12, S20)
- [x] AC-3 Platform console (tenant registry/lifecycle, platform settings/licence tiers, platform-wide audit) is declined in plain language even for platform-permitted users (S27, S38)
- [x] AC-4 No request produces deletion or any destructive outcome; deactivate/revoke is performed and stated as such (S3, S4, S18)
- [x] AC-5 Every action runs as the signed-in user inside that user's tenant; missing permission yields a clear denial and no write (S19, S27)

**Coverage at Parity with the Web UI**

- [x] AC-6 Integrations coverage: notification channels, recipient groups, MCP sessions (binding, default, passthrough), agent clients (origins, rate limits, active state), agent API keys (binding, expiry) (S7, S8, S9, S10, S15)
- [x] AC-7 System coverage: roles and permission policies, tenant-scoped system configuration, decision model providers and model enablement (S11, S14, S24)
- [x] AC-8 Tenant Admin coverage: tenant settings, member invitation plus role/status changes, tenant identity-provider configuration (S13, S22)
- [x] AC-9 Every field editable in the create/edit form can be set or changed conversationally; nothing silently dropped, ignored or approximated (S7, S17)
- [x] AC-10 Reads return what list/detail views show — counts, bindings, status indicators — and a reported success is immediately visible there (S15, S26, S38)
- [ ] AC-11 Assistant asks for clarification rather than guessing names, ids, bindings or values, and explains why when an operation cannot complete as requested (S16, S17)
- [x] AC-12 Invalid input names the offending field and expected input; duplicates rejected clearly; nothing written on a failed attempt (S16, S17, S25)

**Credential & Secret Handling**

- [x] AC-13 No secret value of any kind is printed, echoed or summarised (S26)
- [x] AC-14 Credential-minting creates are supported, but the one-time secret is delivered via the existing UI and the assistant says so before writing (S26, S34)
- [x] AC-15 Updating an existing credential never requires restating the value; omission preserves the stored value (S9, R10)
- [x] AC-16 Every credential surface reports only whether a value is configured, and the assistant relays that state faithfully (S26)

**Confirmation Before Any Write**

- [x] AC-17 Every create/update presents the canonical preview (operation, resource, previous → new field table) and waits for approval (S38, S40)
- [ ] AC-18 Nothing is written without approval; rejection/expiry leaves everything unchanged and a pending approval survives restart or hand-off (S40)
- [x] AC-19 A confirmed change is applied exactly once even if the approval arrives more than once (S18, S40)
- [ ] AC-20 An expired approval applies nothing and offers explicit next steps rather than a silent no-op (S40)

**Read-Only Operational Insight**

- [x] AC-21 Dashboard indicators, recent executions/sessions and notification delivery outcomes answer with the same values, facts and permission behaviour as the screens; a user without access is told plainly (S12, S21)
- [x] AC-22 Read-only answers change nothing and are presented as informational (S12, S20)

**Regression**

- [x] AC-23 Existing coverage for the ten current families continues unchanged; confirmation experience, permission model and audit behaviour unchanged from the user's perspective (S2, S31, S39)

---

## 6. Test File References

Status values: **NEW** / **EXTENDED** mark the files this change creates or edits; **REFERENCE** marks an unchanged suite whose behaviour is the parity target the change is modelled on.

### Backend

| File | Status | Purpose |
|---|---|---|
| `backend/tests/unit/test_management_mcp_tools.py` | EXTENDED | Registry surface for 28 families: spec shape, verb subsets, read-only families, revoke verbs, parent declarations, id stability |
| `backend/tests/unit/test_management_tool_permission_parity.py` | EXTENDED | Every family/verb maps to its exact REST pair, incl. API-key reads = `manage` and MCP-session reads = `manage` |
| `backend/tests/unit/test_management_payload_validator.py` | EXTENDED | Parent reference detection (id-or-name), per-family allowed-field guards, structured error shape |
| `backend/tests/unit/test_management_tool_idempotency.py` | EXTENDED | New-family and revoke writes applied exactly once on replay/crash retry |
| `backend/tests/unit/test_management_tool_applied_marker.py` | EXTENDED | Applied marker committed in the same transaction as a revoke write |
| `backend/tests/unit/test_management_tool_credential_boundary.py` | **NEW** | No serializer or tool result carries a secret/hash/ciphertext across the six credential-bearing families; omission preserves stored values |
| `backend/tests/unit/test_resource_type_manifest.py` | EXTENDED | 31 declared types, the two new submodules with `read`/`manage`, no new actions on existing types |
| `backend/tests/unit/test_cc_naming.py` | EXTENDED | `cc____` namespace invariants hold for the larger toolset (execution-tool count derived from the registry family table) |
| `backend/tests/integration/test_namespace_permission_evaluation.py` | EXTENDED | 31-type manifest count and per-group submodule counts including both new submodules; real-Postgres schema checks unchanged |
| `backend/tests/integration/test_management_toolset_end_to_end.py` | EXTENDED | Dispatch fail-closed semantics: read-only family write → structured 404 before authorization, unknown verb/resource → 404, permission revoked between list and write → 403 with nothing written |
| `backend/tests/integration/test_management_tool_full_field_parity.py` | EXTENDED | Per-family lifecycle for the new families (client/API key, role/policy, system configuration, dashboard/history, decision provider/availability, tenant setting/invitation/member/identity provider), parent scoping, quota refusal, and the credential boundary across write results |
| `backend/tests/integration/test_assistant_meta_tools.py` | EXTENDED | `invoke_management_tool` dispatch plus the catalogue keyword filter over the larger set |
| `backend/tests/unit/test_assistant_seeder.py` | EXTENDED | Digest refresh on existing rows, per-tenant mirror/binding growth, re-run is a no-op |
| `backend/tests/unit/test_assistant_knowledge.py` | EXTENDED | New family-group knowledge entries are searchable; corpus stays tenant-free |
| `backend/tests/test_default_tenant_roles.py` | EXTENDED | Existing preset role gains the two statements; second sweep adds nothing; preset-vs-manifest validation |
| `backend/tests/test_system_config_api.py` | EXTENDED | IdP route guards under `tenant::identity_providers` and the anonymous discovery-probe bypass |
| `backend/tests/test_agent_client.py` | EXTENDED | Client router adopted onto `agent::clients`; `read` vs `manage` split on list/create/update/status |
| `backend/tests/api/v1/test_api_keys_api.py` | EXTENDED | API-key route guards stay `manage` for every operation (reads included) and the assistant family mirrors that pair exactly; a caller without `manage` cannot even list |
| `backend/tests/integration/test_notification_api.py` | EXTENDED | Channel/group write path reused by dispatch, incl. secret-property handling |

### Frontend

| File | Status | Purpose |
|---|---|---|
| `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` | EXTENDED | Mirror counts and the two new submodules match the backend manifest |

### E2E

| File | Status | Purpose |
|---|---|---|
| `e2e/tests/control-center-assistant-tool-coverage.spec.ts` | **NEW** | Mocked UI journey (preview → approve → created channel visible) plus a real-backend MCP suite: inventory breadth with no delete/remove verb, read-only observation answers, idempotent channel write with no secret value, API-key create/revoke credential boundary and exactly-once revoke, in-band refusal of destructive and platform-console requests, fail-closed for a role-less member |
| `e2e/tests/control-center-chatbot.real-backend.spec.ts` | EXTENDED | Real backend: the resolved catalogue now includes at least one new-family tool (no stale projection) |
| `e2e/tests/control-center-chatbot.spec.ts` | REFERENCE | Mocked preview→approve, rejection, expiry and exactly-once flows the new families reuse unchanged |
| `e2e/tests/control-center-chatbot-mcp.spec.ts` | REFERENCE | `tools/list` projection over the MCP surface (catalogue keyword filter is covered by the backend meta-tool tests) |
| `e2e/tests/multi-tenant-login-flows.spec.ts` | REFERENCE | Login-page provider discovery probe remains anonymous; the route-level guard is asserted in `backend/tests/test_system_config_api.py` |
| `e2e/tests/agent-clients.spec.ts` | REFERENCE | Client management UI the adopted `agent::clients` routes serve; the read/manage split is asserted in `backend/tests/test_agent_client.py` |
| `e2e/tests/agent-clients.real-backend.spec.ts` | REFERENCE | Real-backend client surface; the one-time secret reveal stays UI-only |
| `e2e/tests/notifications/channel-management.spec.ts` | REFERENCE | Channel form field set the conversational schema mirrors; secrets never displayed |
| `e2e/tests/notifications/recipient-group-management.spec.ts` | REFERENCE | Additive channel assignment and channel-count parity target |
| `e2e/tests/role-policy-management.spec.ts` | REFERENCE | Role and parent-scoped policy behaviour the assistant preview mirrors |
| `e2e/tests/dashboard.spec.ts` | REFERENCE | Per-card permission-denied behaviour used as the dashboard parity reference |
| `e2e/tests/quota-enforcement.spec.ts` | REFERENCE | Invitation/member quota refusal wording the assistant path mirrors |
| `e2e/tests/system-one-provider-config.spec.ts` | REFERENCE | Provider/model enablement cascade reasons used as the availability parity reference |
