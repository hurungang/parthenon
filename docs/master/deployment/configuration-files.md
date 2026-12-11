# Configuration Files — Master Reference

Parthenon supports file-based configuration as an alternative (or complement) to environment variables for settings that are verbose or need to be shared across multiple pods. This document covers all platform-managed configuration files and how to deploy them.

---

## Services With No Configuration Files

**`mcp-demo-app`** — The MCP Demo App reads all configuration from environment variables. A template file at `mcp-demo-app/.env.example` documents all supported variables with defaults and commentary. The `.env.example` file includes the optional `KEYCLOAK_USER_REALM` and `KEYCLOAK_USER_CLIENT_ID` variables for dual-realm mode. See [environment-variables.md](environment-variables.md) for the full variable reference.

**Platform email integration** — The platform-scoped account-lifecycle sender has **no** configuration file, environment block, bind-mount or ConfigMap. It is configured once in Platform Settings and stored encrypted in the database; the only deployment-side setting is `FRONTEND_BASE_URL` on Control Center (see [environment-variables.md](environment-variables.md) §Platform Email Integration).

---

## Resolution Order

For all settings that support both environment variables and a configuration file, the resolution order is:

1. **Environment variables** — highest precedence; always override file values
2. **Configuration file values** — applied when the corresponding env var is not set
3. **Built-in defaults** — applied when neither an env var nor a file value is present

This follows the [12-factor app](https://12factor.net/) principle: environment variables are the authoritative override mechanism.

> **Scope:** This env-var-first resolution order applies to **runtime infrastructure connections** — PostgreSQL (`POSTGRES_*` / `DATABASE_URL`), Redis (`REDIS_*` / `REDIS_URL`), and telemetry (`TELEMETRY_*`). It does not describe identity-provider configuration: runtime OIDC settings come from the database, while the deprecated `OIDC_*` variables and `config/identity.yaml` are consumed only by the one-time migration. The `SERVICE_BOOTSTRAP_SOURCE_LOG` variable (always enabled at INFO level) logs the resolved configuration source for every runtime infrastructure connection on startup.

---

## `config/telemetry.yaml`

**Purpose**: Declarative override file for backend telemetry configuration. Allows operators to express the full telemetry setup in a single versioned file rather than managing a large set of individual environment variables. Particularly useful for Kubernetes deployments where the same settings apply to all replicas.

**Status**: Optional. The backend starts with safe defaults when the file is absent.

**Source file**: `config/telemetry.yaml` (committed to the repository as an annotated sample)

**Loaded by**: `backend/app/core/config.py` (`TelemetrySettings`). The file path is supplied via `TELEMETRY_CONFIG_FILE`.

### Top-level keys

| Key | Purpose |
|-----|---------|
| `exporter_type` | Active exporter(s); comma-separated string. Matches `TELEMETRY_EXPORTER_TYPE`. |
| `traces_enabled` | Boolean; enable or disable trace collection. |
| `metrics_enabled` | Boolean; enable or disable metrics collection. |
| `logs_enabled` | Boolean; enable or disable log collection via OTEL. |
| `log_level` | Default log level string (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `otlp` | Sub-object matching `OtlpExporterOptions` fields (`endpoint`, `protocol`, `insecure`). |
| `file` | Sub-object matching `FileExporterOptions` fields (`path`, `max_bytes`, `backup_count`). |
| `logfire` | Sub-object matching `LogfireExporterOptions` fields (`token`). |
| `custom` | Sub-object matching `CustomExporterOptions` fields (`endpoint`). |

### Docker Compose

In Docker Compose deployments, mount the file as a bind mount in the `backend` service definition and set `TELEMETRY_CONFIG_FILE` to the in-container path.

The file should be placed outside the image (not baked in) so it can be updated without rebuilding. The compose service definition in `docker-compose.yml` should bind-mount `./config/telemetry.yaml` to a path such as `/app/config/telemetry.yaml` and set `TELEMETRY_CONFIG_FILE=/app/config/telemetry.yaml`.

If per-environment overrides are needed, keep a base file at `config/telemetry.yaml` and layer environment-specific values with env vars — no need for multiple file variants.

### Kubernetes

In Kubernetes, create a ConfigMap from `config/telemetry.yaml` and mount it into the backend Deployment as a volume. The Helm chart (`infra/helm/parthenon/`) should define:

- A `ConfigMap` resource containing the telemetry.yaml content
- A `volume` in the backend Deployment spec referencing the ConfigMap
- A `volumeMount` in the backend container mounting the ConfigMap at a deterministic path (e.g., `/app/config/telemetry.yaml`)
- `TELEMETRY_CONFIG_FILE=/app/config/telemetry.yaml` in the container env block

**When to prefer file-based config over env vars in Kubernetes**: Use the ConfigMap approach when:
- The same telemetry settings apply to all replicas of the backend pod
- You want to version-control the full telemetry configuration as a single artifact
- The configuration involves nested options (OTLP sub-object, file rotation settings) that become unwieldy as individual env vars

**When to prefer env vars**: Use env vars when:
- Settings differ per pod or per namespace (inject at deploy time without touching the ConfigMap)
- A secret value is involved (Logfire token — use a Kubernetes Secret, not a ConfigMap)
- Making a quick targeted override without redeploying the config volume

> **Security note**: `config/telemetry.yaml` must not contain secret values (e.g., `logfire.token`). Supply secrets via environment variables backed by Kubernetes Secrets. The ConfigMap is not encrypted at rest by default.

---

## `config/identity.yaml`

**Purpose**: Legacy identity-provider configuration file. It is the input to the one-time migration that moves connection-level OIDC settings into the database, and it is **not** a runtime configuration source.

**Status**: Migration-only. No runtime service reads this file. After the one-time migration completes, identity-provider configuration is database-backed and managed through the System Config UI. New deployments do not need the file at all.

**Source file**: `config/identity.yaml` (generated at deploy time for bundled Keycloak deployments; excluded from source control — never commit it)

**Used by**: the one-time startup migration that converts connection-level values into `IdentityProviderConfig` rows. There is no runtime settings loader for this file.

### When it is used

- **Upgrading from a release that used the file** — place it where Control Center can read it and set the deprecated `OIDC_*` variables for the migration window only. The migration is idempotent and runs before providers are resolved. Once the database holds the provider configuration, the file and the `OIDC_*` variables can be removed.
- **New deployments** — omit the file. For bundled Keycloak, register the resulting provider through the System Config UI or the setup flow; for external OIDC, register the provider in the System Config UI.

The file contains connection-level values only: client ID, realm, provider URL, and audience. Client secrets are never written to it — they are stored encrypted in the database.

### Runtime resolution order (OIDC settings)

1. **Database provider configuration** — the runtime source of truth, managed through the System Config UI.
2. **Legacy file and `OIDC_*` values** — migration input only; never read after the migration completes.

A missing `config/identity.yaml` after the migration has run is expected and does not cause an error.

> **Note on identity provider registration:** provider registration and discovery (the OIDC Provider Registry) is database-backed. The legacy file is a separate, one-time concern; it never participates in startup validation of a migrated deployment.

---

## nginx Reverse Proxy — Public Integration Gateway Routes

**Purpose**: Expose the Communication Hub third-party integration gateway (`/integrate/*`) publicly while keeping `/api/v1/*` and `/internal/*` behind existing authentication.

**Status**: Optional — only required when `INTEGRATION_GATEWAY_ENABLED=true` on the Communication Hub (see [environment-variables.md](environment-variables.md) §Third-Party Agent Integration Gateway).

### Public routes

| Route | Upstream | Notes |
|-------|----------|-------|
| `POST /integrate/conversations`, `/integrate/conversations/{id}/messages`, `/integrate/conversations/{id}/end` | `communication-hub:8002` | Stateful conversational invocation; client credential authenticated |
| `POST /integrate/submit`, `GET /integrate/session/{id}` | `communication-hub:8002` | Typed async request/response for non-conversational types |
| `GET /integrate/config` | `communication-hub:8002` | White-label widget/theme config (client-ref scoped) |
| `GET /integrate/sdk/*` | `communication-hub:8002` | JS/Python SDK distribution (public) |

### Origin handling

- **Deployment-level allowlist**: `INTEGRATION_CORS_ORIGINS` on Communication Hub — defense in depth applied to every `/integrate/*` request (empty = reject all).
- **Per-client allowlist**: each client's `allowed_origins` (database-backed, set via the client-management UI) is enforced by the CH client-auth middleware; the request `Origin` header must match exactly.
- nginx must forward the `Origin` header unchanged to Communication Hub — do not rewrite or strip it on the `/integrate/*` location blocks.

All other `/integrate/*` paths should not be routed; keep `/api/v1/*` and `/internal/*` behind existing authentication as today.
