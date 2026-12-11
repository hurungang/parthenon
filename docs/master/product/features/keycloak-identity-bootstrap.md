# Keycloak Identity Bootstrap

## Epic Overview
Parthenon offers a bundled Keycloak identity provider that an operator provisions with a setup tool before the platform is started, together with configuration-file and command-line support for ongoing identity management. Provisioning is always operator-invoked: nothing is created automatically at start-up, and the running services only validate that the configured provider is reachable. This removes the need for complex manual configuration of external identity providers and reduces setup friction for new deployments, while keeping a deliberate, auditable step between an empty environment and a working sign-in.

## Business Goals
- Reduce time and errors in first-time identity provider setup
- Increase adoption by simplifying authentication configuration
- Enable version-controlled, team-friendly identity settings
- Support both setup-tool and command-line identity management
- Ensure secure, auditable user access from day one

## Users & Personas
- **New Admins:** Need a simple, guided way to secure their Parthenon instance
- **Team Leads:** Require version-controlled, shareable identity configuration
- **Operators:** Want to manage identity providers via the setup tool, the command line, or scripts
- **End Users:** Expect secure, seamless login with managed access

## User Stories
- As a new admin, I want a documented, operator-run setup step that provisions my bundled identity provider before the platform starts so that I can secure my Parthenon instance without manual configuration.
- As a team lead, I want to manage identity settings in a configuration file so that I can easily share and version-control identity configuration.
- As an admin, I want to use a command-line tool to reconfigure or switch identity providers so that I am not dependent on any user interface for changes.
- As a user, I want to log in using a secure, pre-configured identity provider so that my access is managed and auditable.

## Acceptance Criteria
- Identity provisioning happens only when an operator invokes it — the setup tool (or the consolidated setup command) — before the platform services are started; nothing is provisioned automatically at start-up
- The operator can choose a bundled Keycloak instance or an external OIDC provider (Keycloak or Azure EntraID)
- When bundled Keycloak is chosen, the setup tool provisions and configures it — a Parthenon realm, sign-in client, and admin user with an operator-supplied password — and reports success or failure clearly
- Running services hold no Keycloak administrator credentials; at run time the platform only validates that the configured provider is reachable and fails fast with a clear message when it is not
- There is no pre-sign-in setup screen; external OIDC providers are configured after signing in through System Config or Tenant Settings
- Identity settings are held in configuration that can be overridden per environment, and the setup tool can be re-run to change the identity provider
- The operator can re-run provisioning against an existing environment to bring it up to date, without losing existing users or data
- Start/stop scripts manage the lifecycle of the Keycloak container when it is in use

## Multi-Tenancy Notes

The bundled Keycloak flow and single-tenant setup are unchanged when multi-tenancy is disabled (the default): the deployment simply operates as the root tenant's workspace, only the root tenant's identity providers are used, and sign-in to any non-root tenant workspace is rejected. When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), each tenant registers its own sign-in independently and authenticates **only** through its own provider — there is no shared provider configuration and no fallback chain; the workspace address entered at sign-in selects the tenant whose provider must validate the sign-in. Sign-in uses one unified flow for everyone (workspace address, then provider or platform-issued email + password); the previous discreet "platform admin sign-in" expansion on the tenant sign-in page is removed, with the super-admin break-glass remaining at the root workspace sign-in.

## Out of Scope
- One-click single-provider setup for non-Keycloak/non-Azure providers (external OIDC providers are configured after sign-in through System Config or Tenant Settings)
- Advanced Keycloak customization beyond the standard Parthenon realm and client setup
- Migration of existing user data between identity providers
- In-depth Keycloak management screens within Parthenon
- Provisioning identity providers from a running service, or any automatic provisioning on deployment

## Dependencies & Constraints
- Docker and Docker Compose required for the bundled Keycloak service
- Existing OIDC authentication module in Parthenon
- An operator-run setup path (setup tool or consolidated setup command) is a prerequisite for any identity provider being available
- Environment-level configuration values remain available as overrides
- The credentials used for provisioning must be held by the operator for the duration of the run and never by the running services
- Group-based permissions depend on the mapper provisioning described in [Identity Provider Setup](identity-provider-setup.md)
