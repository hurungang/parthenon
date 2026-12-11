# Auth Infrastructure & Provisioning Test Plan

## What to Test
- Keycloak realm and client auto-configuration (bundled provider)
- Keycloak admin client operations: realm creation, client creation, protocol mapper creation
- Group membership mapper provisioning and idempotency
- Identity bootstrap service: setup state detection, provider provisioning flows
- External OIDC provider registration
- First-run setup wizard: from discovery to config persistence
- Bootstrap certificate issuance (agent-instance and service certs)

## Critical Scenarios

### Keycloak Admin Client
- Admin token acquisition succeeds with valid credentials
- Admin token acquisition fails gracefully with invalid credentials or unreachable server
- Client creation is idempotent — calling twice does not duplicate
- Realm creation is idempotent — calling twice does not error
- Protocol mapper creation is idempotent — skips POST when mapper already exists
- Protocol mapper creation creates the mapper when it does not exist yet
- Protocol mapper creation raises error when target client does not exist
- Protocol mapper creation raises error when Keycloak API returns non-2xx

### Group Claim Mapper Provisioning
- First-time provisioning: the `{client_id}-ui` client receives a "group_membership" protocol mapper
- Reprovisioning (idempotent): when provisioning runs again on an already-configured client, the mapper is NOT duplicated (skip if already exists)
- Mapper failure does not block provisioning: when the Keycloak API returns an error for mapper creation, provisioning continues (mapper failure is non-fatal)
- Existing installations: when an existing installation is reprovisioned (force_reconfigure=true), the mapper is added to the existing client
- JWT includes groups: when a user who is a member of a Keycloak group authenticates, the JWT includes a `groups` claim with the group names

### Bootstrap Service
- `check_setup_state` returns NOT_CONFIGURED when no DB row exists and identity_setup_complete=False
- `check_setup_state` returns CONFIGURED when DB row has is_setup_complete=True
- `check_setup_state` returns NOT_CONFIGURED when DB row has is_setup_complete=False (aborted setup)
- `provision_bundled_keycloak` returns error when keycloak_url is missing
- `provision_bundled_keycloak` returns error when Keycloak is unreachable
- `provision_external_oidc` returns error when client_id is missing
- Group claim mapper is configured during bundled Keycloak provisioning
- Force reconfigure updates existing realm/client configuration

### User-Facing Auth Flows
- OIDC login flow (bundled Keycloak and external provider)
- JWT validation and token expiry handling
- JWT `groups` claim triggers automatic group assignment via GroupClaimMapper
- GroupClaimMapper creates UserGroup records for matching claims
- Users receive group roles on first login
- No regression in existing auth flow after group claim mapper provisioning changes
- Platform-issued (email+password) sign-in admission: a correct password for an `unverified` account is refused with a distinct `email_not_verified` outcome and **no token minted**; a wrong password stays generic (no existence oracle); a verified account signs in normally; a federated account bypasses the gate
- Workspace resolution after authentication: one-membership direct entry, multi-membership chooser, explicit-workspace entry, refusal for a workspace the user does not belong to, existing no-access outcome when no active workspace exists
- The intermediate workspace-selection credential is short-lived and single-purpose and is rejected by every protected API (it can never act as an API token)
- Platform-token validation on internal routes recalculates generation: a stale `credential_version` is refused while legacy tokens without the claim read as generation 0
- Communication Hub delegates platform-token validation to Control Center and fails closed when Control Center is unreachable or answers non-200

## Edge Cases & Risks
- **Empty groups**: Users with no Keycloak group memberships get an empty `groups` array — GroupClaimMapper returns no assignments (existing correct behavior)
- **Client UUID not found**: If the client doesn't exist, mapper creation fails gracefully
- **Keycloak version compatibility**: The `oidc-group-membership-mapper` protocol mapper is available in Keycloak 18+
- **Keycloak unreachable mid-session**: OIDC callback failures are handled gracefully with user-facing error message
- **Stale group claim assignments**: When a user's `idp_claim_value` changes, re-login updates group membership
- **First-run setup interruption**: Aborted setup (DB row with is_setup_complete=False) returns NOT_CONFIGURED, allowing restart
- **Auth middleware failures**: User Cache or Group Claim Mapper exceptions are caught and logged without crashing the request
- **Token expiry mid-session**: Refresh flow is triggered; user is not logged out silently
- **Verification gate as oracle**: returning `email_not_verified` for a wrong password, or only for existing addresses in a distinguishable way, would turn admission into an enumeration oracle
- **Selection credential promoted to API token**: any protected endpoint accepting it is a security defect; expiry and replay must both be rejected
- **Workspace removed between credential check and selection**: selection re-checks tenant status and fails safe instead of entering a dead workspace
- **Legacy token without a generation claim**: must read as generation 0 or every pre-existing session is force-logged-out at deploy

## Acceptance Criteria Checklist
- [x] Protocol mapper is created during provisioning
- [x] JWT includes `groups` claim after mapper is added
- [x] `GroupClaimMapper` creates UserGroup records for matching claims
- [x] Users receive group roles on first login
- [x] Idempotent — reprovisioning does not duplicate mappers
- [x] No regression in existing auth flow
- [x] Bootstrap certificate issuance continues to work (agent-instance and service certs)
- [ ] An unverified platform account is refused with `email_not_verified` and receives no token; a wrong password stays generic
- [ ] A verified platform account signs in normally, and a federated account is unaffected by the gate
- [ ] One-membership sign-in enters directly; multi-membership sign-in offers the chooser; an unauthorized workspace is refused
- [ ] The workspace-selection credential is short-lived and rejected by protected APIs
- [ ] Legacy platform tokens (no generation claim) still validate; stale generations are refused; CH fails closed without CC

## Test File References

### Backend Unit Tests
| File | Purpose |
|---|---|
| `backend/tests/services/identity/test_keycloak_admin_client.py` | Unit tests for `KeycloakAdminClient`, including `create_group_membership_mapper` idempotency, creation, error handling |
| `backend/tests/services/identity/test_bootstrap_service.py` | Unit tests for `IdentityBootstrapService`: setup state detection, bundled Keycloak provisioning, external OIDC provisioning |
| `backend/tests/unit/test_group_claim_mapper.py` | Unit tests for `GroupClaimMapper`: matching claims to groups, empty claims, multi-group assignment |
| `backend/tests/unit/test_bootstrap.py` | Unit tests for certificate bootstrap endpoint: agent-instance and service cert issuance, auth validation, CN format |
| `backend/tests/security/test_bootstrap_security.py` | Security tests for bootstrap: unauthorized access, key validation, deny-by-default enforcement |
| `backend/tests/api/v1/test_signin_admission_gate.py` | Platform sign-in admission: `email_not_verified` refusal with no token, generic wrong password, verified sign-in, federated bypass, confirm unlocking sign-in without a session |
| `backend/tests/api/v1/test_workspace_selection_api.py` | Login-password branches, select-workspace exchange, selection credential rejected by protected APIs |
| `backend/tests/services/test_credential_generation.py` | `credential_version` claim stamping/reading, DB-aware validation, reset/change invalidation, CC platform-tier enforcement |
| `backend/tests/communication_hub/test_platform_token_validation_cc.py` | CH delegates platform-token validation to CC and fails closed for every failure mode |
| `backend/tests/unit/test_platform_account_auth.py` | Membership resolution and selection-credential signing/expiry/purpose |

### Backend Integration Tests
| File | Purpose |
|---|---|
| `backend/tests/api/v1/test_setup_identity.py` | Integration-style API tests for identity setup: realm/client provisioning flow → state persistence |

### E2E Tests
| File | Purpose |
|---|---|
| `e2e/tests/auth-required/auth.spec.ts` | E2E auth flow: OIDC login, token handling, session management |
| `e2e/tests/auth-required/group-claim-mapper.spec.ts` | E2E verification of JWT groups claim flow (planned — not yet implemented) |
| `e2e/tests/auth-required/oidc-callback.spec.ts` | E2E verification of OIDC callback handling and user profile creation |
| `e2e/tests/workspace-signin.spec.ts` | Branded `/<workspace>/login`, plain-login direct entry + workspace finder, multi-workspace chooser, unknown-workspace recovery |

### Related Test Plans
- **Identity & Auth user-facing flows**: `docs/master/qa/test-plans/identity-test-plan.md` — covers role/permission enforcement, user group management, access requests, policy management. The auth infrastructure tests in this plan complement the user-facing identity tests in that plan.
