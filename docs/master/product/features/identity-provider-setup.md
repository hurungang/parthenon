# Identity Provider Setup — Group Membership Mapper Provisioning

## Epic Overview

Parthenon's operator-run identity bootstrap (see [Keycloak Identity Bootstrap](keycloak-identity-bootstrap.md)) provisions a group membership mapper on the Keycloak sign-in client whenever a bundled Keycloak identity provider is provisioned or reprovisioned. This ensures that the sign-in credentials issued by Keycloak carry the user's group memberships, enabling the platform's group-based permission system to correctly assign roles to users from their Keycloak groups — with no manual administrator step required.

## Business Goals
- Eliminate silent permission failures caused by missing group membership in sign-in credentials
- Create the group membership mapper automatically as part of operator-run identity provisioning
- Support reprovisioning for existing installations to add the mapper
- Ensure repeatable mapper creation (safe to run multiple times)

## User Stories
- As a platform administrator, I want group membership mapping to be provisioned as part of identity setup so that group-based role assignment works out of the box.
- As a platform administrator, I want to reprovision the identity provider to add mapping to an existing setup without data loss.
- As an existing user, I want to receive correct group-based roles after reprovisioning on my next login.

## Key Capabilities

### Automatic Group Membership Mapper Creation

When a platform administrator provisions a bundled Keycloak identity provider by running the setup tool or the command-line setup, the provisioning step adds a group membership mapper to the Parthenon sign-in client. The mapper makes Keycloak include the authenticated user's group memberships in every sign-in credential it issues.

### Repeatable Mapper Creation

Mapper creation is safe to run multiple times. If the group membership mapper already exists on the client, provisioning detects it and skips it — no duplicate mappers are created, and existing settings are left untouched.

### Reprovisioning Support

An administrator can reprovision the identity provider at any time. This gives an existing client that predates group membership mapping the same mapper as a newly provisioned one, so older installations are brought up to date without being rebuilt.

### End-to-End Group Claim Flow

With the mapper in place, group membership reaches the permission system end to end:

1. Keycloak includes the user's group memberships in the sign-in credentials issued to authenticated users
2. The platform reads those group memberships when it validates the sign-in
3. Each group membership is matched against the sign-in claim value recorded on the corresponding Parthenon group
4. Users are assigned to the correct Parthenon groups and inherit their roles

No separate administrator step is needed once provisioning has run: role inheritance follows automatically from the grouping an administrator has already recorded.

## Identity Provider Credentials

A tenant's identity-provider configuration carries a client secret. That secret is a tenant secret: unreadable at rest, bound to the owning tenant and record, and never returned once saved. The configuration surface shows only whether a secret is configured; an administrator replacing it re-enters it rather than reading the current value back, and connection tests confirm it works without exposing it (see [Secret Protection](secret-protection.md)).

## Impact on Existing Setups

- **New installations**: group membership mapping works out of the box once operator-run provisioning completes — no additional steps needed
- **Existing installations**: administrators should reprovision the identity provider to add the mapper to their existing client. After reprovisioning, users receive group-based role assignments on their next login
- **External identity providers (e.g., Azure EntraID)**: this capability applies only to the bundled Keycloak provider. Administrators using external providers must configure group claim mapping in their own identity provider

## Acceptance Criteria
- The group membership mapper is created on the Keycloak sign-in client by the provisioning step of the operator-run setup for bundled Keycloak
- Sign-in credentials carry the user's group memberships once provisioning completes
- Group-based role assignment works on first login after setup
- Reprovisioning adds the mapper to existing clients without creating duplicates
- External OIDC providers are unaffected — group claim mapping is configured in the external provider
- A saved client secret is never returned; the configuration shows only a configured / not-configured indicator, and changing the secret requires re-entry

## Multi-Tenancy Notes

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), identity-provider configuration becomes strictly per-tenant: each tenant admin configures their own provider independently, and each tenant authenticates **only** through its own provider — there is no shared provider configuration and no fallback chain. Signing in to a tenant succeeds only with an active membership and role in that tenant; anyone else receives a clean "no access to this workspace" message (never a redirect loop). Everyone signs in through one unified flow — enter a workspace address, then sign in via that tenant's provider or a platform-issued email + password; there is no separate platform login page (the super-admin break-glass remains at the root workspace sign-in).

Each provider configuration also carries an optional **default tenant role** (seeded presets only: Tenant System Admin / Agent Manager / Agent Executor / Agent Viewer) for first-sign-in auto-onboarding: a first-time OIDC sign-in to a tenant with a default role configured creates the membership automatically with that role; if unset, the tenant stays invitation-only. Default-role changes affect only future first-time sign-ins — existing memberships are never altered. Group-claim mapping and SCIM provisioning remain out of scope for tenant onboarding.

## Out of Scope
- Managing Keycloak groups from Parthenon (groups must be created in Keycloak Admin Console)
- Automatic group-to-role mapping configuration (administrators must record the matching sign-in claim value on each group)
- Provisioning group membership mappers on external OIDC providers
- Migration of existing users between identity providers

## Prerequisites

- Each Parthenon group must carry the sign-in claim value that matches its Keycloak group name for role inheritance to work
- Keycloak groups must be created separately in the Keycloak Admin Console — group management is not handled by the provisioning flow
- The Keycloak administrator credentials used during provisioning must have permission to manage clients and their mappers; these credentials are supplied to the setup step by the operator and are never held by the running services
