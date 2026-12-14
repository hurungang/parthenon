# Epic PRD: Workspace Sign-In & Config Clarity

## Epic Overview

Workspace identity is implicit almost everywhere. The verification email drops it, password sign-in assumes the account's single owned workspace, and a shared "sign in to your workspace" link does not exist — so a member of one workspace keeps landing in another, or in none, without a clear way to recover. Separately, the System Config surfaces front-load long explanatory prose, pushing the controls people actually need below paragraphs they must read every time. This epic makes the workspace explicit and shareable, adds a safe post-sign-in workspace chooser for people who belong to more than one, carries the workspace through verification and login, and reduces every configuration screen to the key information plus a `?` popover for the detail. It also closes a tenant-isolation defect where a workspace's dashboard could show another workspace's MCP session token health.

## Business Goals

- Let a workspace administrator share one link that signs a member into that workspace, with the workspace name visible.
- Make the workspace survive the verification journey: the email names it, the landing page shows it, and the login screen is already pointed at it.
- Remove the "wrong workspace" dead end: every password user can reach the workspace they belong to, and multi-workspace users choose explicitly.
- Make configuration screens scannable: status, selection and the primary action stay visible; explanation moves behind a `?` popover.
- Guarantee workspace isolation on the dashboard: one workspace never sees another workspace's credential health.

## Users & Personas

- **Workspace Administrator** — shares a sign-in link with the team and expects members to land in the right workspace without instructions.
- **Invited Member** — received an invitation or verification email; needs the workspace context to be obvious and preserved.
- **Multi-Workspace Consultant / Platform Staff** — belongs to several workspaces; needs to choose one after authenticating and switch later without re-registering.
- **Platform Administrator** — configures identity, models, email and tenancy; needs controls first, documentation on demand.

## User Stories

- As a workspace administrator, I want a shareable `/<workspace>/login` link, so that my members land in the correct workspace.
- As a member verifying my email, I want the email and landing page to name my workspace, so that I know where I am being signed in.
- As a member who forgot the workspace, I want to sign in first and then pick my workspace, so that I am not blocked.
- As a multi-workspace user, I want to choose the workspace after password sign-in, so that I never land in the wrong one.
- As a single-workspace user, I want to go straight in without an extra step.
- As a platform administrator, I want configuration screens to show status, the selector and the action, with a `?` for the explanation, so that I can work quickly.
- As a returning user, I want my remembered workspace highlighted like an account alias, so that I do not have to re-enter it — while still being able to sign in without it.
- As a workspace member, I want the dashboard to show only my workspace's token health, so that another workspace's credentials never appear.

## Acceptance Criteria

**Workspace isolation on the dashboard**
- A workspace with no MCP servers shows no MCP session token-health items, even when other workspaces have expired sessions.
- A workspace with its own sessions sees exactly its own items, never another workspace's.

**Shareable workspace sign-in**
- `/<workspace>/login` renders the login screen branded with that workspace's name; an unknown or suspended workspace shows a clear "workspace not found" state with a link to sign in elsewhere.
- The workspace name is displayed prominently, not only the slug — like an account alias.
- A remembered workspace is highlighted on the plain login screen, and a platform user can always sign in with email + password without naming a workspace (a multi-workspace account chooses afterwards).

**Verification carries the workspace**
- The verification email names the workspace and links to the verification page with the workspace address.
- The verification landing page shows the workspace and its success action continues to that workspace's login.
- Verification still succeeds without the workspace parameter (older emails); the workspace is then derived from the account.

**Password sign-in and workspace choice**
- A user with one active workspace signs in and enters it directly.
- A user with more than one active workspace is asked to choose after entering credentials; the chosen workspace is the one entered.
- A user with no active workspace is refused with the existing no-access outcome.
- A password user can sign in without knowing the workspace name and still reach the chooser.
- A workspace-scoped login rejects a user who is not a member of that workspace, without revealing whether the workspace exists to unauthenticated callers beyond the public discovery surface.
- The intermediate selection credential is short-lived, single-purpose and cannot be used to call product APIs; an expired one returns the user to sign-in.

**Configuration clarity**
- Every configuration surface shows status (configured/not configured), the primary selector or toggle, and the primary action without explanatory paragraphs inline.
- A `?` control next to each section opens a popover/dialog with the full explanation; the information remains available, not removed.
- Blocking warnings (something the user must fix) remain visible inline, not hidden behind `?`.
- No configuration capability is lost; behaviour is unchanged.

## Out of Scope

- Changes to OIDC multi-workspace handling (already present).
- Creating workspaces, invitations, or changing roles/permissions.
- Password policy, MFA, or credential hashing.
- A custom domain per workspace (links use the workspace address path).
- Redesigning non-configuration administration pages.
- Visual rebranding beyond workspace name display.

## Dependencies & Constraints

- Only Control Center reads or writes the database; the selection flow runs entirely in Control Center.
- The selection credential is stateless and signed by Control Center; it must be rejected by the normal API authentication path.
- No password is retained client-side; selection happens after credential verification, never by re-sending credentials.
- Existing links and bookmarks (`/login`) keep working; the workspace path is additive.
- Existing tenants and users are unaffected; the verification change is backward compatible with emails already sent.
