# PRD: Platform User Password Reset & Change

## Epic Overview

Parthenon supports two kinds of human sign-in: people who authenticate entirely at their own identity provider, and **platform-issued accounts** — email and password credentials issued by Parthenon itself, used by self-serve and trial tenants. Platform accounts can register and sign in today, but there is no way to reset a forgotten password and no way to change a known one. A trial tenant that forgets its password is permanently locked out, and every such case becomes a manual support incident with no self-serve path back in. This epic closes that gap for platform-issued accounts only: a user who forgets their password can recover it by email from the sign-in page without contacting anyone, and a signed-in user can change their password deliberately. The epic is deliberately narrow — it restores a baseline expectation of any password-based product so that self-serve onboarding does not end in a dead end.

## Business Goals

- Eliminate password-related lockouts as a support incident class for trial and self-serve tenants — forgotten passwords are recovered by the user, unaided.
- Reduce time-to-recovery for a locked-out user from "raise a ticket and wait" to a self-service action measured in minutes.
- Give every signed-in platform user a safe way to rotate a password they believe is exposed, without an administrator.
- Make credential recovery trustworthy: account existence is never revealed, recovery links are short-lived and single-use, and a successful recovery signs the account out everywhere, including the session it was performed in.
- Extend the platform's existing email delivery — a platform-scoped SMTP/SendGrid/Resend sender configured in platform settings — onto the account-recovery path, so account-lifecycle mail is honest and dependable: no silent failures and a clear operator-owned fallback when email is unavailable.

## Users & Personas

- **Trial / Self-Serve Tenant Owner (primary)** — registered with an email and password, owns a workspace, has no administrator above them to reset anything. Needs to get back in after forgetting a password.
- **Platform-Issued Account Member** — invited or self-registered member of a workspace who signs in with Parthenon-issued credentials. Needs a routine way to change a password they suspect is weak or shared.
- **Tenant Administrator** — responsible for member access in a workspace. Needs to know what happens when a user is locked out and what the fallback is when email delivery is unavailable.
- **Platform Operator** — runs the deployment and owns whether outbound email works. Needs the password flows to fail loudly and honestly, never silently.
- **OIDC-Federated User (secondary)** — signs in through an external identity provider. Needs to be clearly told that their credentials belong to their provider, not to Parthenon.

## User Stories

- As a trial tenant owner who has forgotten my password, I want to request a reset from the sign-in page and receive a link by email, so that I can set a new password and get back into my workspace without contacting support.
- As a person requesting a reset, I want the same confirmation whether or not the email matches an account, so that I cannot be used to discover who has an account here.
- As a user who has just reset my password, I want every signed-in session — including the one I reset from — to be signed out and to be emailed that my password changed, so that I know my account is safe.
- As a signed-in platform user, I want to change my password by supplying my current password and a new one, so that I can rotate a password I no longer trust.
- As a user who belongs to more than one workspace with the same account, I want to be told plainly that a password change affects my account everywhere, so that I am not surprised by being signed out elsewhere.
- As a platform operator, I want users to see an honest, actionable message when email delivery is not configured, so that I am not blamed for a silent failure.
- As an OIDC-federated user who lands on a reset request, I want to be told to use my identity provider, so that I do not chase a flow that can never work for me.
- As an administrator, I want a documented fallback for a locked-out user when email is unavailable, so that I have a clear path instead of an improvised workaround.

## Acceptance Criteria

**Self-service reset**

- A platform user who has forgotten their password can request a reset from the sign-in page and receive a reset email without any administrator or support involvement.
- The confirmation shown after requesting a reset is identical whether the email belongs to a platform account or to nobody — same wording, same timing, same next step.
- The reset link works once. Opening it after it has been used, after a newer request was made, or after the expiry window has passed is refused with a clear explanation and a route to request a new link.
- After a successful reset, the user is signed out everywhere, including the session they are currently in, and must sign in again with their new password; the old password no longer works.
- Requesting resets repeatedly in a short period is throttled, and the user sees a "try again later" message naming what to do next.
- A new password that does not meet the existing password requirements is rejected with a specific, actionable message before it is accepted.

**After a successful reset or change**

- After a password reset, every signed-in session for that account is signed out, including the session in which the reset was performed; the person must sign in again with the new password.
- After a signed-in password change, every other signed-in session for that account is signed out; the person performing the change stays signed in.
- The account's email address receives a notification that the password was changed.
- The change applies to the account, not to a workspace: the same person signing in to any workspace they belong to uses the new password, and the product says so before the change is made.

**Signed-in password change**

- A signed-in platform user can change their password by supplying their current password and a new one; a wrong current password is refused with a clear message.
- The new password confirmation must match, and mismatches are caught before submission.
- Users signed in through an external identity provider are not offered this flow and see a message directing them to their provider.

**Federated users**

- A federated user attempting a password reset is told that their credentials are managed by their identity provider and shown how to reach it, rather than being sent a link or a generic confirmation.

**Email availability**

- If outbound email is not configured or a send fails, the user sees an honest message that the email could not be sent and what to do instead — never a success message for an email that never left the system.
- Other product behaviour is unaffected when email is unavailable; only the email-dependent parts of these flows degrade, and they degrade visibly.

## Out of Scope

- Multi-factor authentication of any kind.
- Linking or unlinking an OIDC identity to a platform account.
- Changing password complexity rules, expiry, history, or reuse policy beyond what the platform already enforces.
- Bulk or administrator-initiated password resets, and administrator visibility of a user's password.
- Email verification for newly registered accounts.
- Password changes initiated from the identity provider, or synchronisation of credentials between Parthenon and an identity provider.
- Any use of the platform's existing email capability for product or marketing notifications.

## Dependencies & Constraints

- **Email delivery must be configured by the operator.** The platform sends account-lifecycle mail through its singleton platform email integration (SMTP, SendGrid or Resend) with platform-scoped delivery records; this epic puts that capability on the account-recovery path rather than introducing it. The operator must configure the platform email integration and prove it with a test send: a password reset request arrives before sign-in and the account may span several workspaces, so a tenant-scoped channel cannot be used. Until the integration is configured and working, the email-dependent flows cannot complete and must say so.
- **Platform-issued accounts only.** Federated users are out of reach by design — their identity provider owns their credentials.
- **Accounts are tenant-independent.** One account can belong to several workspaces, so a credential change is account-wide; the product must communicate this rather than implying a workspace-scoped effect.
- **Existing password rules apply unchanged.** Reset and change reuse the current password requirements; this epic does not redefine them.
- **No new support burden by default.** The fallback path for a locked-out user when email is unavailable must be documented for tenant administrators, since no administrator-driven reset is introduced.
- **Trust and privacy are product requirements, not implementation details.** Non-enumerable responses, single-use short-lived links, throttling, and session invalidation are part of what users are promised.
