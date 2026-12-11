# Identity and Access Management (IAM)

## Overview

The IAM module governs user and agent identity, role assignment, and policy-based permission authorization. The permission enforcement model is **deny-by-default with policy-based allow**: a role is assigned policies, each policy declares allowed actions on resource types, and the Permission Engine resolves effective permissions at request time.

> **Note**: The core enforcement model (deny-by-default, policy-based allow, role → policy → resource resolution) is **unchanged** from the legacy system. The only difference is that resource type identifiers now use the `module::submodule` naming convention instead of flat identifiers. Under multi-tenancy, all evaluation is **contained within the session's resolved tenant** — the permission engine's global tenant-less role collection has been removed, and legacy global roles migrated into the root tenant as ordinary tenant roles.

## Authorization Flow

Policy creation and runtime authorization check flow through the same namespaced pipeline:

```mermaid
flowchart TD
    FE[Frontend Policy Editor] -->|"POST/PUT namespaced type"| API[Policy API]
    API -->|"writes module::submodule"| DB[(PostgreSQL<br>policy_statements)]

    EP[Protected API Endpoint<br/>declares resource type + action] -->|"permission check at the boundary"| ENG[Permission Engine<br/>authorization decision]
    ENG -->|"validates against"| MAN["Resource Type Manifest<br/>registered types + module groups"]
    ENG -->|"queries allow policies"| DB
    ENG -->|"allowed / denied"| EP
    EP -->|"denied → 403 response, handler never runs"| FEE[Frontend Error Display]
    EP -->|"allowed → handler runs"| OK[200 OK]

    BS[Bootstrap Service] -->|"system_admin<br>module=*::*"| DB
    MIG[Alembic Migration] -->|"transforms legacy"| DB
```

### Three-Level Wildcard Resolution

At authorization check time, the Permission Engine resolves effective permissions at three specificity levels, evaluated most-specific-first:

| Level | Pattern | What it Matches |
|---|---|---|
| Exact | `agent::roles` | Only the specified `module::submodule` |
| Module wildcard | `agent::*` | Any submodule under the specified module |
| Global wildcard | `*::*` | Every registered resource type |

Wildcards are additive — a role holding both `agent::*` and `system::audit` can access all agent submodules plus system audit. **Containment invariant**: every grant, including wildcards, is evaluated ONLY within the session's resolved tenant — a wildcard never crosses tenants, and `platform::` resource types exist only in the root tenant's role space, so a tenant user (even a tenant root) can never hold them. New tenant-management and license-management resource types are registered in both the backend and frontend manifests.

## Component Responsibilities

| Component | Responsibility |
|---|---|
| **Permission Management UI** | Provides administrators with interfaces to manage user roles, policies, and resource permissions |
| **Endpoint permission gate** | Every protected endpoint declares the resource type and action it requires; the gate identifies the authenticated caller, asks the Permission Engine for a decision, and denies the request before the handler executes |
| **Permission Engine** | Central authorization decision: evaluates policy statements against the requested resource type and action, resolving wildcards at three levels of specificity (exact match → module-level `agent::*` → global `*::*`); all evaluation is contained within the session's resolved tenant |
| **ResourceTypeManifest** | Central registry in `backend/app/core/resource_types.py` mapping all `module::submodule` resource types to their allowed actions; validated at startup; mirrored in the frontend as `RESOURCE_TYPE_MANIFEST` |
| **Policy Statements** | Database-backed policy rules linking user roles to allowed resources, actions, and optional tag conditions |

## Resource Type Naming Convention

All resource types follow the two-level namespaced format `module::submodule`:

| Module | Example Resource Types |
|---|---|
| `agent` | `agent::management`, `agent::roles`, `agent::identities`, `agent::trails`, `agent::data`, `agent::outputs`, `agent::skills`, `agent::sops`, `agent::model_configs`, `agent::schedules`, `agent::data_types`, `agent::api_keys`, `agent::clients`, `agent::human_intervention`, `agent::runtime_control` |
| `integration` | `integration::mcp_hub`, `integration::notifications`, `integration::control_center` |
| `system` | `system::observability`, `system::permissions`, `system::system_config`, `system::system_one`, `system::decision_tools` |
| `tenant` | `tenant::settings`, `tenant::members`, `tenant::identity_providers` |

### Manifest, Module Groups and Preset Propagation

A new submodule is not registered by adding a string: it must be declared in the backend `ResourceTypeManifest` **and** placed in the matching module group, and mirrored in the frontend `RESOURCE_TYPE_MANIFEST` plus its module groups. Three consequences follow:

- **Presets derive from the manifest** — built-in role presets are computed at import time, so a new submodule is picked up by the preset *definition* automatically.
- **Existing preset rows need a top-up** — a startup sweep that only seeds entirely missing preset roles never revisits a role that already exists, so an adopted submodule must be added to existing preset policies by an idempotent statement top-up. Until that runs, a tenant whose system-admin role was seeded earlier is refused on the adopted route while `*::*` holders are unaffected.
- **Containers are automatic** — `agent::*`, `integration::*`, `system::*` and `tenant::*` wildcards cover a new submodule by construction, and a type that cannot be expressed as a namespaced submodule (bare `agent`) still needs `*::*` or an explicit statement, which is exactly why surfaces that require `manage` adopt a namespaced type.

The frontend mirror must ship in the same change or the mirror test fails.

## Key Flows

| Flow | Path |
|---|---|
| **API authorization** | Protected endpoint → permission check at the boundary (resource type + action) → manifest validation → policy evaluation → allow (handler runs) or deny (403, handler never runs) |
| **System startup** | The Permission Engine validates manifest entries at init; unknown resource types are rejected before any wildcard evaluation |

## RolePolicyDialog: Batch Save Flow

Administrators manage role policies through the **RolePolicyDialog**, which replaces the legacy inline-table expansion pattern. The dialog supports two editing modes and commits all policies in a single atomic batch operation.

```mermaid
sequenceDiagram
    actor Admin
    participant Dialog as RolePolicyDialog
    participant API as Batch Policy Endpoint
    participant DB as PostgreSQL

    Admin->>Dialog: Click "Manage Policies"
    Dialog->>API: GET policies for role
    API-->>Dialog: Current policy list
    Dialog-->>Admin: Show dialog (Form view)

    alt Form View Edit
        Admin->>Dialog: Add/edit/delete policies
    else JSON Source Code View
        Admin->>Dialog: Toggle to JSON view
        Admin->>Dialog: Edit JSON, Validate
        Dialog-->>Admin: Validation result (parse/structure)
    end

    Admin->>Dialog: Click Save
    Dialog->>API: Batch policy endpoint
    API->>DB: DELETE existing + INSERT new (atomic txn)
    DB-->>API: OK
    API-->>Dialog: Updated role with policies
    Dialog-->>Admin: Close dialog, refresh parent table
```

The batch policy endpoint serves both editor views through a single atomic transaction. Sending an empty array clears all policies for the role.

## Policy Input

Policy editors support both structured form-based input and raw JSON editing, with free-text wildcard pattern entry for custom resource type specifications. The frontend mirrors the backend `ResourceTypeManifest` to validate resource types at input time.

This pattern supports entering partial wildcards (`agent::mana*`), module wildcards (`agent::*`), global wildcards (`*`), and exact namespace matches — either by selecting from the grouped dropdown or by typing directly. The Autocomplete component renders manifest options grouped by module (Agents, Integrations, System) while accepting free-text input that passes through to the API unchanged.

## Agent Management Panel Permission Gating

The [Agent Management Panel](agent-management-panel.md) reuses existing `agent::*` resource types only — **no new manifest entries** and no permission-resolution changes: `agent::roles`, `agent::identities`, `agent::skills`, `agent::sops`, `agent::data_types`, `agent::model_configs` (agent CRUD actions have no explicit binding and degrade through the standard API error surfaces). A denied (403) slot list query disables that slot's actions with an explanatory localized note instead of an error; structured 403 detail renders through the standard permission alert components in-dialog and the global permission snackbar. The backend Permission Engine remains the single enforcement point.

## Sandboxed Scripts

Sandboxed scripts bind to the agent session under the same dual identities
as the LLM agent loop — the sandbox allowlist adds **no new identity or
permission pathway**. A script can do only what its owning agent type's
resolved permission set already allows, exercised exclusively through the
session-bound tool client; permission evaluation and enforcement are
unchanged.
