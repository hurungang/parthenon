# Module: identity — Tech Spec

## Overview
The identity module owns four concerns: the platform's RBAC layer and role assignments, the policy-based authorization machinery, the identity provider / OIDC subsystem, and the tenant-isolation invariants that hold across all three. Detail lives on the three spec pages below; this hub keeps only cross-cutting material.

**RBAC layer**: roles, permissions, identity records, user groups, platform users and access requests. Roles carry permission sets that decide what a human user, AI agent or service account may do; principals receive roles directly, through groups, or through the access-request workflow.

**Authorization**: policy statements are evaluated by the `PermissionEngine` deny-by-default against the namespaced `module::submodule` resource-type manifest, and every grant — wildcards included — stays inside the session's tenant. Tags and tag values are the condition vocabulary used by policy statements.

**Identity providers**: configuration is database-backed (`identity_provider_configs`, one row per tenant and scope) and managed after sign-in through System Config / Tenant Settings. There is no pre-auth setup wizard and no runtime read of a YAML identity file. Provisioning is an operator/CLI-invoked operation handled exclusively by the `setup/` tool; runtime services validate provider reachability at startup and never provision. Authentication itself is a three-tier pipeline (super admin credentials → OIDC per-provider JWT validation via the registry → public fallback), with a super admin account bootstrapped from environment variables for disaster recovery.

**Tenant identity plane**: OIDC resolution is the tenant's own `(tenant, scope)` slot only — the root tenant's slot when multi-tenancy is off. No shared slot, no fallback chain, no workspace switching.

> **Namespace note**: The platform has two distinct permission systems — the agent permission system (controls AI agent access) and the user permission system (controls human user access). All user permission API routes use the `/user-*` prefix; frontend routes use `/user-permissions` as the base path.

---

## Spec Pages

| Page | Covers |
|---|---|
| **[RBAC & role assignments](rbac.md)** | Roles, permissions, identity records, user groups, platform users, access requests, and the role/grant CRUD surfaces |
| **[Permissions & resource types](permissions.md)** | Policy statements and tag conditions, the Permission Engine and authorization boundary, the namespaced `module::submodule` resource-type manifest with its frontend mirror |
| **[Identity providers & OIDC](identity-provider-oidc.md)** | Identity bootstrap (bundled Keycloak, external Keycloak, Azure EntraID), the database-backed OIDC provider registry, the three-tier auth pipeline, super admin, and the setup endpoints |

Larger changes belong on the page that owns the affected area. Keep this hub for cross-cutting material only: infrastructure components and tenant-isolation invariants.

---

## Components — Infrastructure

| Component | Description |
|-----------|-------------|
| `keycloak` (Docker Compose service) | Official `quay.io/keycloak/keycloak` image with health-check on `/health/ready`; backend `depends_on` this service being healthy; mounts `infra/keycloak/realm-import/` for dev-time realm pre-import |
| `parthenon-realm.json` | Minimal Keycloak realm definition for dev-time import; includes the `parthenon-api-ui` OIDC client |

---

## Strict Tenant Isolation
Identity provider configuration is strictly per-tenant: resolution is exact tenant matching, with no tenant-less "shared" slot and no fallback-wide lookup:

- `OIDCProviderRegistry` resolution is the tenant's own `(tenant, scope)` slot only; the root tenant slot serves tenancy-off deployments. Nothing widens across tenants: token validation for a tenant-bound login context only accepts providers resolvable for that exact tenant.
- `get_default_provider` resolves the default provider within the bound tenant (root tenant when multi-tenancy is off) — never a platform-global default.
- `OIDCConfigService` enforces per-tenant scope uniqueness on `identity_provider_configs` (migration `c9d0e1f2a3b4`).
- Signed tenant headers (`X-Internal-Tenant-*`) carry the resolved identity context on all internal hops; see the [multi-tenancy spec](../multi-tenancy/tech-spec.md).

---

### Strict Tenant Isolation — Code Reference Map
| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `OIDCProviderRegistry` | class | Strict per-tenant provider cache: own-slot resolution (root slot when tenancy is off), no tenant widening | `backend/app/services/oidc_provider_registry.py` |
| `OIDCProviderRegistry.get_default_provider` | method | Default provider resolution within the bound tenant (root tenant when tenancy off) | `backend/app/services/oidc_provider_registry.py` |
| `OIDCConfigService` | class | Per-tenant provider CRUD with strict per-tenant scope uniqueness | `backend/app/services/oidc_config_service.py` |
| `_multi_tenancy_on` / `_root_tenant_id` | functions | Tenancy-switch and root-tenant helpers for config scoping | `backend/app/services/oidc_config_service.py` |
| Per-tenant IdP scope uniqueness | migration | Unique tenant scope on `identity_provider_configs` | `backend/alembic/versions/c9d0e1f2a3b4_unique_tenant_scope_on_identity_provider_configs.py` |

---

## Code Reference Map — cross-cutting

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `keycloak` service | Docker Compose | Keycloak container definition with health check and realm-import volume | `docker-compose.yml` |
| `parthenon-realm.json` | Keycloak config | Dev-time realm definition with `parthenon-api-ui` OIDC client | `infra/keycloak/realm-import/parthenon-realm.json` |
