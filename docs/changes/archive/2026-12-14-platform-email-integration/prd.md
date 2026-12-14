# PRD: Platform Email Integration

## Epic Overview

The platform can send email today only on behalf of a tenant: notification channels (SMTP, SendGrid, Resend) belong to a workspace and are resolved from the workspace in which an action happens. But the two most important account-lifecycle messages are sent *before any workspace exists* — confirming the address a new self-serve account registered with, and letting a platform-issued user recover a forgotten password. Neither has a legitimate sender today, so registration never establishes that the address is real, and password recovery has no route to the user (the in-progress `platform-user-password-reset` change currently plans to work around this by borrowing a designated root-tenant notification channel). This epic makes the platform itself a first-class email sender: a single platform-level email integration, configured and owned by platform operators in platform settings, usable by any platform-level email feature, with a test-send for confidence and honest reporting of whether it can actually send. It then puts that integration to work for its two consumers — email verification at self-serve registration and the delivery of password-reset mail — and makes verification a gate: a self-serve account and its workspace are created at registration, but the owner cannot sign in and the workspace is not usable until the address is confirmed. Because verification is now mandatory, self-serve registration is offered only when the platform integration can send, and every unverified account keeps a clear resend path until it is activated. Tenant-level notification channels are left exactly as they are.

## Business Goals

- **One defined sender for platform mail**: 100% of platform lifecycle email (registration verification, password reset, password-changed notice) leaves through the platform email integration; 0 flows depend on a tenant channel or have an undefined sender.
- **Operator self-sufficiency**: a platform operator can go from no email configured to a verified, working integration from platform settings in under 10 minutes, without a redeploy or a support ticket, confirmed by test-send.
- **No stranded accounts**: 100% of self-serve registrations either produce an account that can complete verification or are refused up-front with an honest message when verification email cannot be sent; no account is created that its owner has no path to activate.
- **Honest and traceable sends**: 0 user-facing claims of "email sent" or "address verified" without a corresponding successful send or verification, and any "the email never arrived" is answerable from the platform's own delivery record — sender, consumer, time, and failure reason.
- **Zero credential disclosure**: 0 responses, screens, logs, exports or audit entries expose a platform email credential value; every surface shows only a configured / not-configured indicator.

## Users & Personas

- **Platform Operator / Platform Admin** (a root-tenant member holding a platform role) — owns whether platform mail works. Needs to configure one integration, prove it with a test send, see at a glance whether it is working, and never be asked to read a credential back off a screen.
- **Prospective Tenant Owner** (self-registering visitor) — supplies an email and password and creates a workspace, then must confirm the address before first sign-in. Needs clear instructions, reliable verification mail, and a resend path if it never arrives.
- **Platform-Issued Account User** — signs in with Parthenon-issued credentials across one or more workspaces. Needs recovery mail to actually arrive, or to be told honestly that it cannot.
- **Support / Operations** — investigates "I never got the email". Needs the consumer, timestamp and failure reason without asking the operator to guess.
- **Security & Compliance Stakeholder** — needs platform-level credentials protected to the same standard as tenant credentials and never exposed, and a record of who changed the integration or sent a test.
- **Tenant Administrator** (explicitly outside this capability) — manages their own tenant's notification channels. Needs to be certain that platform email is not theirs to read, change, or pay for, and that their channels are unchanged.
- **OIDC-Federated User** — signs in at an external identity provider. Needs to be told that credential and verification email is their provider's responsibility, not Parthenon's.

## User Stories

- As a platform operator, I want to configure one platform email integration in platform settings, so that platform lifecycle mail has a single, deliberate sender that no tenant owns or depends on.
- As a platform operator, I want to send a test message to an address I choose and see the real outcome, so that I know the integration works before a real user depends on it.
- As a platform operator, I want the integration's health stated plainly — never configured, not yet verified, working, or failing with a reason — so that I can tell "broken" from "untested" without reading logs.
- As a platform operator, I want to update or remove the integration without ever having a credential echoed back to me, so that configuring email never becomes a disclosure.
- As a self-registering visitor, I want to confirm my email address after registration, so that my account is established as reachable and my workspace is not tied to a mistyped address.
- As a newly registered user, I want to be blocked from signing in until I verify my address, so that my new workspace is protected from anyone who mistyped or guessed my email.
- As a newly registered user whose verification email did not arrive, I want a resend option and a plain explanation, so that I can complete verification without contacting support.
- As a platform-issued user who has forgotten a password, I want the reset email to be sent by the platform itself, so that recovery works even though I am not signed in, may belong to several workspaces, and no workspace has email configured.
- As a user requesting a reset, I want the response to look the same whether or not my address has an account, so that I cannot be used to discover who has an account here.
- As a support engineer, I want a record of each platform email attempt with its consumer and failure reason, so that I can answer "did it send, and why not?" without guessing.
- As a tenant administrator, I want platform email to be entirely invisible and untouchable from my workspace, so that I know platform credentials are not mine to see or change.
- As an OIDC-federated user, I want to be told that verification and credential email belongs to my identity provider, so that I do not wait for a message Parthenon will never send.

## Acceptance Criteria

**Platform email integration management**

- A platform admin can configure exactly one platform email integration from platform settings, choosing an email family the platform already supports (an SMTP relay, or an email API provider such as SendGrid or Resend) and the sender identity it sends from.
- Saving an integration requires a sender address and the provider-specific required settings; missing or invalid input is rejected with a specific, actionable message, and the integration is not saved in a half-configured state.
- On save, the integration appears in platform settings showing its provider family, sender address, a credential **configured** indicator, and its current availability status.
- Reopening the integration pre-populates every non-secret setting with its current value; the credential field is blank and marked configured, and saving without re-entering it preserves the stored credential.
- Replacing a credential succeeds and the new value is never echoed back — not in the form, a confirmation, a response, or an audit entry.
- A platform admin can send a test message to an address they choose and is told plainly whether it sent or failed, with the provider's reason on failure; the result updates the integration's status and last-test time.
- A platform admin can disable or remove the integration after an explicit confirmation; afterwards it shows **not configured**, email-dependent steps say so honestly, and a new integration can be configured from scratch (proving the removal).
- After saving, testing, disabling or removing from the integration dialog, the platform settings surface reflects the new state without a manual page reload.
- Tenant administrators and tenant users cannot see platform email settings and cannot read or change the integration; any attempt is refused with a clear permission message and reveals nothing about the configuration.
- Every configuration change, test send, disable and removal is recorded with actor, time and outcome, and no record contains a credential value, fragment, or length.

**Honest availability reporting**

- The integration reports one of four states a non-specialist can act on: **not configured**, **configured but not yet verified**, **working** (with the time of the last successful send), and **failing** (with the time and reason of the last failure).
- "Configured" is never presented as "working": status only becomes working after a successful send, and a failure moves it to failing until a later send succeeds.
- Every send attempt — verification, password reset, password-changed notice, or test — is recorded once with its consumer, recipient address, outcome, timestamp and failure reason; attempts never record a credential, message body, link or token.
- The product never claims an email was sent unless the attempt succeeded, and never claims an address is verified unless verification happened.
- When the integration is not configured, every email-dependent step is visibly annotated with the same message for every visitor, and no address-specific behaviour is introduced.
- When the integration is failing, the rest of the platform is unaffected: only the email-dependent steps degrade, they degrade visibly, and the product does not retry silently into a false success.
- The integration is available wherever platform settings are reachable, independently of the tenancy switch: platform mail works the same with multi-tenancy on or off.

**Email verification at self-serve registration**

- A visitor who self-registers creates the account, workspace and root membership, but **no authenticated session is issued**: the account starts **unverified**, the visitor is directed to check their email, and the workspace cannot be used until the address is confirmed.
- **Unverified blocks sign-in**: a platform-issued account cannot sign in until its email is verified, and no workspace capability is available to it. Submitting the correct password for an unverified account is refused with an **email-not-verified** message that explains what to do and offers a resend; because the caller proved knowledge of the password, this is an actionable refusal rather than a generic failure, but it still withholds all workspace access.
- Self-serve registration is offered only when the platform email integration is configured and enabled. When it is not configured, disabled, or known to be failing, the registration form is unavailable with one honest message for every visitor stating that verification email cannot be sent and registration cannot proceed; no account or workspace is created.
- If a verification send fails after the account is created, the visitor is told honestly that the message could not be sent, the account stays **unverified**, and a resend action is offered on the confirmation screen and on the sign-in refusal so the account can be activated once email is restored — never a claim that a message was sent.
- Resending a verification message is throttled, and a user who asks too often sees a "try again later" message naming what to do next.
- The verification link works once: opening it after use, after a newer message was requested, or after the expiry window has passed is refused with a clear explanation and a route to request a new one.
- Successful verification changes the account's status immediately and enables sign-in; the result page tells the user they can now sign in and does so without requiring a manual page reload. Opening a verification link again reports that the address is already verified without any further effect.
- Verification is bound to the address registered at the time: requesting verification repeatedly, before verifying, never creates a second account or workspace and never invalidates the existing one.
- The verification message contains only what the recipient needs to complete verification and exposes no workspace, membership, or other account details.
- Users who sign in through an identity provider are not sent platform verification mail and are told their credentials and address are managed by their provider; their sign-in is unaffected by this gate.

**Password-reset delivery (platform-issued accounts)**

- A reset request for a platform-issued account is delivered through the platform email integration; delivery works from the sign-in entry point before any workspace is selected, for an account that belongs to no workspace yet or to several.
- No tenant notification channel is consulted for reset mail, and a workspace with no email configured can neither block nor receive platform reset mail.
- The confirmation shown after requesting a reset is identical whether or not the address matches a platform account — same wording, same timing, same next step.
- Because the confirmation cannot vary per address, unavailability is communicated as a deployment-level fact to every visitor: when the integration is not configured or marked failing, the reset entry point carries the same honest "reset email is currently unavailable" message for all visitors, and never claims a reset email was sent.
- Each reset request that reaches the platform integration is recorded as an attempt with its recipient address, outcome and failure reason, so an operator or support engineer can answer "did it send, and why not?" for that address.
- A password reset never bypasses verification: if the account is still unverified, completing a reset leaves sign-in blocked until the address is verified, and the reset completion surface says so plainly and offers a resend.
- The "your password changed" notification required by `platform-user-password-reset` is also delivered through the platform email integration; when the integration is unavailable it degrades honestly and never blocks the password change itself.
- This epic changes only how reset and password-changed mail is carried; the reset and change flows themselves — link lifetime, single use, throttling, password rules and session invalidation — remain as specified by `platform-user-password-reset`.

**Credential protection for the integration**

- The integration's credential (relay password or email API key) is protected at rest so that a copy of the platform database alone cannot reveal it, and it is used only by the platform's own mail service at send time — never by agents, tenant services or clients.
- No response, screen, export, notification, log, error message, audit entry or monitoring record ever contains a platform email credential value.
- The integration is platform-scoped, not tenant-scoped: it is not listed among any tenant's notification channels, is not routed by a tenant, and is not adopted by or exported to a tenant.
- A platform email credential is protected to the same standard as tenant credentials; a copy of the database alone reveals nothing usable.

## Out of Scope

- Redesigning, extending, or migrating tenant-level notification channels (SMTP, SendGrid, Resend, webhook, Teams/Slack), recipient groups, or their delivery log — unchanged by this epic.
- Using platform email for agent/SOP notifications, product announcements, onboarding sequences, marketing, or in-app notifications.
- Multiple platform email integrations, per-consumer routing, provider failover, or per-tenant sender identities.
- The design of the password reset and change flows: token lifetime, throttling rules, session invalidation and password policy remain owned by `platform-user-password-reset`. This epic delivers the mail path only, including carriage of the password-changed notice.
- Changing an account's email address, and any re-verification that such a change would require.
- Automatic cleanup, reassignment, or deletion of accounts and workspaces that never complete verification.
- Multi-factor authentication, email-based second factors, or sign-in codes.
- Rich or branded email templates, per-tenant or per-language template management, and editable mail copy.
- Deliverability engineering: sending-domain authentication (SPF/DKIM/DMARC), dedicated IPs, bounce and complaint processing, and inbox-placement analytics.
- Self-service email provider signup or vendor account provisioning.

## Dependencies & Constraints

- **Predecessor and supersession.** `platform-user-password-reset` (in progress) currently plans to send account-lifecycle mail through "a designated root-tenant email channel resolved from a platform setting". This epic **supersedes that design**: platform lifecycle mail is carried by a first-class, platform-scoped email integration owned by platform settings, and no root-tenant notification channel is designated or borrowed. The predecessor change becomes a consumer of this capability; its reset, change and password-changed-notification flows stay in force, and only their mail-delivery assumption changes. Tenant-level channels remain exactly as specified for tenant notifications.
- **Platform mail precedes tenant context.** Registration verification and reset requests happen before a workspace is chosen or while an account may span several workspaces, so the delivery path must not depend on any tenant, tenant setting, or tenant credential.
- **Platform email is operator-owned and mandatory for self-serve onboarding.** The platform remains usable without email for OIDC-federated users and existing accounts, but self-serve registration and first sign-in for a new platform-issued account depend on a working integration. When it is unavailable, registration is refused up front, unverified users cannot sign in, and every surface says so honestly — the product never creates an account it cannot tell the user how to activate, and never reports success it did not achieve.
- **Platform admins only.** The integration is visible and editable only to root-tenant members holding a platform role. Tenant administrators must not be able to read or change platform-level credentials, and no tenant-visible surface may expose the integration's existence in a way that implies tenant ownership.
- **Secrets are never returned.** Following the platform's credential-protection rule, every surface shows only a configured / not-configured indicator; omitting a credential on update preserves the stored one, and a replacement is never echoed back.
- **One authoritative sender.** Exactly one platform email integration is in force at a time, with one sender identity, so there is never ambiguity about which configuration a lifecycle message used.
- **Non-enumerability constrains failure messaging.** The reset confirmation must stay identical for matching and non-matching addresses, so email failure can only be communicated as a deployment-level state to all visitors — never per address. This is a product requirement, not a delivery detail.
- **Operator owns the mail provider relationship.** Sender-domain authentication, provider account standing, quotas and reputation are the operator's responsibility at their chosen provider; the platform reports outcomes but cannot fix a blocked domain.
- **Verification is bound to one address.** Because the account's address is what is being confirmed, a later change of address would require re-verification; that change flow is not part of this epic and must not be assumed.
- **Verification starts with this capability.** Accounts that already exist when email verification ships are grandfathered as verified so that nobody is retroactively nagged about an address they supplied before the feature existed. Verification applies to new self-serve registrations from rollout onward.
- **All user-facing text is translatable.** Every string in the platform settings surface, the verification screens and sign-in refusal, the reset entry point, and the availability messages must be authored through the platform's translation mechanism, with no hardcoded copy.
- **Auditability.** Who configured, changed, tested, disabled or removed the integration, and the outcome of each platform email attempt, must be answerable after the fact.
