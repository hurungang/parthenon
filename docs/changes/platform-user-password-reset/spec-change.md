# Spec Change: Platform User Password Reset & Change

Delta against the product specification. Records what changes in master product docs, at business level only.

## Affected Spec Areas

| Master spec area | Effect |
|---|---|
| [Multi-Tenancy — Self-Serve Registration & Tenant Root](../../master/product/features/multi-tenancy.md) | Registration is no longer a one-way door; recovery after a forgotten password is added for platform-issued accounts. |
| [Multi-Tenancy — Unified Workspace-Address Sign-In](../../master/product/features/multi-tenancy.md) | Sign-in page gains a "forgot password" entry point and a reset flow; the two sign-in methods are now distinguished by what the user can do about a lost credential. |
| [Multi-Tenancy — Tenant Admin Module](../../master/product/features/multi-tenancy.md) | Tenant administrators gain a documented fallback for a member locked out while email delivery is unavailable. |
| [Foundation Platform — What It Does / Who Uses It](../../master/product/features/foundation-platform.md) | Adds platform-issued credential lifecycle (reset, change, notification) to the platform's described identity capabilities, and records the operator obligation to configure and test the platform email integration for account-lifecycle mail, on the email capability the platform already has. |

## New Capabilities

**Self-service password reset (platform-issued accounts)**
A user who has forgotten a password requests a reset from the sign-in page, receives a single-use, short-lived link by email, and sets a new password. Accessible without sign-in; no administrator involvement.

**Authenticated password change (platform-issued accounts)**
A signed-in user changes their password by supplying the current password and a new one, confirmed before submission.

**Credential-change notification and session invalidation**
A successful change or reset emails the account holder that the password changed. A signed-in change signs out the account's other sessions and keeps the acting session signed in. A reset signs out every session on the account, including the one that completed the reset, so the user signs in again with the new password.

**Account-wide credential semantics**
A password change is communicated and behaved as an account-wide change spanning every workspace the account belongs to — not a change scoped to the current workspace.

**Honest handling of unavailable email**
When the platform email integration is not configured, or a send fails, the affected steps report that the email could not be sent and what to do next, instead of reporting success or failing silently.

**Clear routing for federated users**
Users who sign in through an external identity provider are told, on attempting either flow, that their credentials are managed by their provider.

## Modified Capabilities

**Platform-issued sign-in — recovery posture**
- *Before*: A platform-issued account could register and sign in, but a forgotten password meant permanent lockout for that account, with each case handled as a manual support incident.
- *After*: A forgotten password is recoverable by the user through email without any support contact; the account is no longer a dead end. The reset itself ends every session, so the user signs in afresh with the new password.

**Registration follow-up (trial / self-serve onboarding)**
- *Before*: Onboarding was complete at registration; nothing addressed what happens if the credential is later lost.
- *After*: Onboarding includes an expectation of self-recovery; the trial journey no longer terminates at a forgotten password.

**Password rules in force**
- *Before*: Password requirements applied only where a credential was first set.
- *After*: The same requirements are enforced at reset and at change, with specific feedback when a candidate password is rejected. The rules themselves are unchanged.

**Operator obligation for account-lifecycle mail**
- *Before*: Email delivery already existed through notification channels (SMTP, SendGrid, Resend) with delivery logging, but no platform-level sender existed for account-lifecycle mail, so reset requests had no route to the user.
- *After*: The platform's email capability is put on the account-recovery path through the singleton platform email integration. The operator obligation is to configure and test that integration (in platform settings), because reset requests arrive before sign-in and an account may span several workspaces; a tenant-scoped channel is never used.

## Removed Capabilities

None. No existing capability is removed or narrowed. This change is additive to platform-issued account handling and leaves federated sign-in behaviour as-is.

## Spec Update Instructions

- **`docs/master/product/features/multi-tenancy.md`**
  - Extend *Self-Serve Registration & Tenant Root* with a note that platform-issued credentials are recoverable by the user and that this is what makes self-serve tenancy viable.
  - Extend *Unified Workspace-Address Sign-In* to mention the reset entry point on the sign-in page and that federated users are directed to their provider.
  - Add a short capability subsection describing the two flows at business level: email-based reset (single-use, time-limited, non-enumerable response, throttled) and signed-in password change (current password required).
  - State plainly that an account is tenant-independent, so a password change applies everywhere the account is used.
  - Extend *Tenant Admin Module* with the administrator's fallback expectation when a member is locked out and email delivery is unavailable.
  - Add acceptance criteria covering: unaided recovery by a trial user; identical confirmation for an address with no account vs. a platform-issued address (a federated-only address is the one documented exception, directed to its provider); refusal of expired/used links; throttling message; a signed-in change signs out other sessions and keeps the acting session, while a reset signs out all sessions and requires a fresh sign-in; notification email sent in both cases; wrong current password refused; federated user redirected to provider; honest message when email is unavailable.

- **`docs/master/product/features/foundation-platform.md`**
  - Add platform-issued credential lifecycle (reset, change, notification, session invalidation) to *What It Does*.
  - Add "users locked out of platform-issued accounts" to *Who Uses It* alongside existing personas.
  - Record that account-lifecycle mail is carried by the platform email integration, and that configuring and testing it is an operator obligation, with the honest-degradation expectation.

- **Cross-cutting**
  - Keep the two sign-in methods clearly distinguished wherever credentials are described: federated credentials belong to the identity provider; platform-issued credentials belong to Parthenon and are managed under this spec.
  - Do not introduce authentication technology, message formats, or storage details in master product docs.
