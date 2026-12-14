# Architecture: Workspace Sign-In & Config Clarity

## Changed Components

| Component | Change |
|---|---|
| Control Center — platform account auth | Password sign-in resolves active memberships instead of only the owed/root membership; optionally constrained by a workspace address. Issues a short-lived selection credential when more than one membership exists, and a tenant-bound session once a workspace is chosen. |
| Control Center — email verification | Verification requests carry the workspace they were created for; the link and message include it; confirmation returns it so the landing page can continue into that workspace. |
| Control Center — dashboard token health | Session health resolves through the tenant-scoped parent server, so the request's tenant scope constrains the result. |
| Web UI — login | New `/<workspace>/login` route; workspace branding; post-credential chooser; "forgot workspace" path; all existing `/login` entry points remain. |
| Web UI — verification | Shows the workspace from the link, continues to that workspace's login. |
| Web UI — configuration | Shared help popover; concise inline content across System Config, Identity Providers, Decision Model Providers, Platform and Workspace Settings. |

**Unchanged:** Agent Runtime and Communication Hub. The selection flow and workspace resolution happen entirely in Control Center and the browser; no key, credential, or new tenant data crosses the service boundary.

## New Components

```mermaid
flowchart LR
    U[User] -->|"POST credentials"| LP[Platform Password Login]
    LP -->|"1 membership"| TT[Tenant-bound session]
    LP -->|"N memberships"| SC[Selection credential]
    SC -->|"POST workspace"| SW[Workspace Selection]
    SW -->|"membership check"| TT
    U -->|"GET /verify-email?token&workspace"| VE[Verification Landing]
    VE -->|"POST confirm"| VC[Verification Confirm]
    VC -->|"workspace"| LP
    U -->|"GET /workspace/login"| WL[Workspace Login Route]
    WL -->|"public discovery"| TD[Tenant Discovery]
```

## Integration Points

- **Workspace discovery** — the login route reuses the existing public tenant lookup to resolve a workspace address to a name; an unresolved address fails safe to a recovery state.
- **API tenancy** — API calls continue to carry the bound workspace in `X-Tenant`; the selection credential is never accepted as an API bearer token and carries no tenant-bound claims.
- **Verification** — the workspace stored on the verification request is optional; pre-existing requests resolve the workspace from the account at confirmation time.

## Data Flow Changes

```mermaid
sequenceDiagram
    participant U as User
    participant UI as Web UI
    participant CC as Control Center
    U->>UI: email + password at /acme/login
    UI->>CC: POST /auth/login-password {email, password, workspace?}
    CC->>CC: verify credential + active memberships
    alt one membership or matching workspace
        CC-->>UI: tenant-bound session
    else several memberships
        CC-->>UI: selection credential + workspace list
        UI->>U: choose workspace
        U->>UI: pick "Acme"
        UI->>CC: POST /auth/select-workspace {selection, acme}
        CC->>CC: re-check membership + tenant active
        CC-->>UI: tenant-bound session for Acme
    end
```

## Security Boundaries

- The selection credential is signed, short-lived, single-purpose, names only the authenticated subject and allowed workspace ids, and is rejected by the normal authentication path.
- Membership is re-checked at selection time; the credential alone never authorizes a workspace.
- A user who is not a member of the addressed workspace is refused; the public discovery surface remains unchanged.
- No password or secret is stored in the browser beyond the existing session token.

## Master Arch Update Instructions

- `docs/master/architecture/modules/identity.md` — add the workspace sign-in path, the chooser and the selection credential purpose; update the login diagram.
- `docs/master/architecture/modules/control-center/architecture.md` — add the selection endpoint and token-purpose rejection to the auth pipeline.
- `docs/master/architecture/modules/multi-tenancy.md` — note that password sign-in targets any active membership.
- `docs/master/architecture/security/secret-protection.md` — no change; reference only if the selection credential is described as a secret (it is not).
