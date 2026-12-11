# Spec Change: Platform Email Integration

Delta against the product specification. Records what changes in master product docs, at business level only.

## Affected Spec Areas

| Master spec area | Effect |
|---|---|
| [Notification Integration](../../master/product/features/notification-integration.md) | Email delivery is no longer tenant-only. Adds a platform-scoped email integration as a distinct capability beside tenant notification channels; the channels themselves are unchanged. |
| [Multi-Tenancy — Self-Serve Registration & Tenant Root](../../master/product/features/multi-tenancy.md) | Registration still creates the account, workspace and root membership, but now issues **no session**: the visitor lands on a check-email screen and the account starts **unverified**. Registration is offered only when platform email is configured and enabled; when it is not, registration is refused up front and nothing is written. |
| [Multi-Tenancy — Unified Workspace-Address Sign-In](../../master/product/features/multi-tenancy.md) | Sign-in gains an **admission gate**: a platform-issued account is admitted only after its email is verified. Correct credentials on an unverified account are refused with a distinct, actionable "email not verified" message and a resend path, never workspace access. Also gains deployment-level availability messaging for reset mail, and federated users are routed to their provider rather than to platform mail. |
| [Foundation Platform — What It Does / Who Uses It](../../master/product/features/foundation-platform.md) | Platform-issued credential lifecycle gains email verification as a **sign-in gate**; the operator obligation changes from designating a root-tenant channel to configuring a platform email integration in platform settings, and self-serve onboarding becomes dependent on it. |
| [Secret Protection](../../master/product/features/secret-protection.md) | The protection guarantee's scope extends to a platform-scoped credential family — the platform email integration — which is not tenant-bound but is bound to the platform settings record. |
| Password reset (pending, from `platform-user-password-reset`) | The planned "designated root-tenant channel resolved from a platform setting" delivery design is superseded by the platform email integration. No shipped capability changes; only the delivery assumption in the pending spec. Completing a reset does not bypass verification. |

## New Capabilities

**Platform email integration (platform settings)**
A single, platform-scoped email integration configured by platform admins in platform settings: provider family (the email families the platform already supports), sender identity, and a protected credential. It is the authoritative sender for any platform-level email feature and is not owned by, routed through, or visible to any tenant.

**Test send and availability state**
An operator-initiated test message to an address of their choosing, and a four-state availability model — not configured, configured but not yet verified, working (with last successful send time), failing (with last failure reason and time). Status distinguishes "untested" from "broken" without reading logs.

**Platform email delivery record**
One record per platform email attempt — consumer (registration verification, password reset, password-changed notice, test send), outcome, timestamp, and failure reason — readable by platform admins and support, never containing a credential, message body, link or token.

**Platform account sign-in admission (verification gate)**
A platform-issued account is admitted to sign-in only after its email address is verified. With the correct password on an unverified account, sign-in is refused with a distinct, actionable "email not verified" refusal that explains what to do and offers a resend — never a generic failure and never any workspace access. Because the caller has proven knowledge of the password, the refusal may name the account's state; it still withholds every workspace capability and every session. When the address is verified, sign-in proceeds normally and the workspace becomes usable.

**Email verification at self-serve registration (mandatory gate)**
An account created by self-serve registration is created together with its workspace and root membership but **no session is issued**: the visitor is directed to a check-email screen and the account starts **unverified**. Verification is what unlocks sign-in and the workspace — there is no advisory-but-usable phase. The visitor can resend a verification message (throttled) from the check-email screen, and the message carries a single-use, time-limited link bound to the registered address. Successful verification changes the account's status immediately and enables sign-in.

**Registration availability gate**
Self-serve registration is offered only when the platform email integration is configured and enabled. When it is not configured, disabled, or known to be failing, the registration form is unavailable with one honest message shown to every visitor stating that verification email cannot be sent and registration cannot proceed; no account, workspace or membership is written.

**Honest unavailability signalling**
When platform email is not configured or failing, every email-dependent step says so plainly and identically to all visitors, never claims a message was sent, and never claims an address is verified. Non-email behaviour — federated sign-in and existing verified accounts — is unaffected.

**Reset mail carried by the platform integration**
Password-reset mail for platform-issued accounts is delivered by the platform integration from the sign-in entry point, without a workspace context, and without consulting any tenant channel. Delivering a reset never bypasses verification: an unverified account remains unable to sign in after completing a reset, and the reset completion surface points the user to verification with a resend path.

## Modified Capabilities

**Email delivery capability — scope**
- *Before*: Email existed only as a tenant-owned notification channel (SMTP, SendGrid, Resend), resolved from the tenant in which an action occurred, with channel-scoped delivery logging.
- *After*: Email delivery has two distinct scopes. Tenant notification channels are unchanged and still serve agent, SOP and manual notifications. A platform-scoped integration serves platform lifecycle mail and depends on no tenant. The two never substitute for one another.

**Self-serve registration and account status**
- *Before*: A visitor registered with an email and password, was signed in, received a workspace instantly as its root user, and the account carried no notion of whether the address was reachable.
- *After*: Registration still creates the account, workspace and root membership, but issues **no session**: the visitor lands on a check-email screen and the account starts **unverified**. Registration is offered only when platform email is configured and enabled; when it is unavailable, registration is refused up front with one honest message and nothing is written. The workspace exists from the moment of registration but is not usable until the address is verified.

**Account verification posture**
- *Before*: There was no concept of a verified or unverified address on a platform-issued account.
- *After*: Verification is a **hard gate**. An unverified account cannot sign in and cannot use its workspace; it is activated only by confirming the address. Verification is bound to the address registered, delivers a single-use, time-limited link, supports a throttled resend, and changes status immediately on success. There is no "proceed unverified" path and no advisory prompt that leaves the workspace usable.

**Sign-in admission for platform-issued accounts**
- *Before*: A correct email and password was sufficient to sign in to all of a platform-issued account's workspaces; there was no verification precondition.
- *After*: Sign-in is admitted only after the address is verified. Submitting the correct password for an unverified account is refused with a distinct, actionable "email not verified" message and a resend path, and no session or workspace access is granted. When the integration is unavailable, the resend path reports honestly that the message cannot be sent and the account stays unverified. Federated (identity-provider) sign-in is unaffected by this gate.

**Password reset and verification interaction**
- *Before (pending)*: A completed password reset restored sign-in access; verification did not exist as a gate.
- *After*: A completed reset never bypasses verification. An unverified account remains unable to sign in after resetting its password, and the reset completion surface says so plainly and offers a resend. When the address is already verified, the reset works as specified by `platform-user-password-reset`.

**Grandfathering of existing accounts**
- *Before*: Not applicable — no verification status existed.
- *After*: Accounts that already exist at rollout are treated as verified so nobody is retroactively locked out of an address supplied before the feature existed. From rollout onward, new self-serve registrations start unverified and are subject to the gate.

**Platform lifecycle mail routing (supersedes the pending password-reset design)**
- *Before (planned in `platform-user-password-reset`, not shipped)*: Account-lifecycle mail would use a notification channel designated at the root tenant and resolved through a platform setting, with the operator obliged to designate such a channel.
- *After*: Platform lifecycle mail is carried by a first-class platform email integration owned by platform settings, configured once by a platform admin and used by every platform-level consumer. The root-tenant-channel designation is dropped from the design; tenant channels remain tenant-owned and are never used for platform lifecycle mail.

**Operator obligation for account-lifecycle mail**
- *Before*: Configure tenant notification channels, and (per the pending change) designate one root-tenant channel for account lifecycle.
- *After*: Configure the platform email integration in platform settings and verify it with a test send. The obligation is expressed once, in one place, and its state is reported back as not configured / untested / working / failing. Because verification now gates sign-in, self-serve onboarding depends on this obligation being met.

**Reset request confirmation and failure messaging**
- *Before (pending)*: Reset confirmation had to be identical for matching and non-matching addresses, and email failure had to be reported honestly — two requirements in tension with no stated resolution.
- *After*: The tension is resolved by scope: the confirmation stays identical per address, and unavailability is reported as a deployment-level state to every visitor. Failure is honest without becoming an account-existence oracle.

**Credential protection scope**
- *Before*: The protection guarantee enumerated tenant credentials — MCP, model and decision-model providers, identity providers, agent tokens, notification channels.
- *After*: The same guarantee extends to the platform email integration's credential. It is protected against a database copy, never returned to any client, and reported only as configured or not-configured. It is bound to platform settings rather than to a tenant.

**Tenant administrator boundary**
- *Before*: Tenant administrators configured their own notification channels; there was no platform-scoped email surface to be excluded from.
- *After*: The platform integration is invisible and immutable from every workspace. Tenant administrators keep full authority over their own channels and none over platform email.

## Removed Capabilities

- **Root-tenant notification channel as the platform lifecycle sender** — removed from the *pending* plan of `platform-user-password-reset` before it shipped. No shipped capability, screen, setting, or tenant behaviour is removed by this change, and tenant notification channels retain every capability they have today.
- **Advisory ("verify later") verification posture** — the earlier draft's notion that an unverified account could still sign in, use its workspace, and dismiss a prompt in account settings is dropped. Verification is a gate, not a suggestion; no surface describes an unverified account as usable.

## Spec Update Instructions

- **`docs/master/product/features/notification-integration.md`**
  - Add a short "Platform Email Integration" section above or beside the tenant channel material: one platform-scoped integration, configured by platform admins in platform settings, serving platform lifecycle mail, available with multi-tenancy on or off.
  - State the boundary explicitly: platform email is not a notification channel, is not tenant-owned, is never resolved from a tenant, and does not appear in tenant channel lists or the tenant delivery log.
  - Record the availability model (not configured / untested / working / failing), the test send, and the platform-scoped delivery record with consumer and failure reason.
  - Add acceptance criteria for: singleton configuration; credential shown only as configured; test send reporting the true outcome; status transition only after a real send; tenant administrators unable to see or change it; audit of every change and attempt.
  - Keep the tenant-level channel, recipient group, delivery audit and multi-tenancy notes unchanged.

- **`docs/master/product/features/multi-tenancy.md`**
  - Rewrite *Self-Serve Registration & Tenant Root*: registration still creates the account, workspace and root membership but issues **no session**; the account starts **unverified** and the visitor lands on a check-email screen. Add the **registration availability gate**: self-serve registration is offered only when platform email is configured and enabled, and when it is unavailable registration is refused up front with one honest message and nothing is written.
  - Rewrite *Unified Workspace-Address Sign-In* to add the **sign-in admission gate**: a platform-issued account is admitted only after its email is verified; correct credentials on an unverified account get a distinct "email not verified" refusal with a resend path and no workspace access. Keep the deployment-level reset-mail availability messaging and the routing of federated users to their provider, and note that federated sign-in is unaffected by the gate.
  - Replace any "unverified but usable" wording: an unverified account cannot sign in and cannot use its workspace.
  - Add acceptance criteria for: no session at registration; unverified sign-in refused with an actionable message and resend; successful verification enabling sign-in immediately without reload; single-use, time-limited link bound to the registered address; throttled resend available from the check-email screen and the sign-in refusal; registration refused up front (nothing written) when platform email is unavailable; grandfathering of pre-existing accounts as verified; password reset never bypassing verification.
  - Note that platform email is configured in platform settings by platform admins and is not a tenant setting.

- **`docs/master/product/features/foundation-platform.md`**
  - Add **email verification of platform-issued accounts as a sign-in gate** to *What It Does*, and add operators of platform email configuration to *Who Uses It*.
  - Replace the operator obligation wording: configure and verify a **platform email integration**, rather than designate a root-tenant notification channel, and note that self-serve onboarding depends on it.
  - Add a line to the Platform Data Protection Guarantee paragraph that the platform email integration credential is covered by the same guarantee, reported only as configured.

- **`docs/master/product/features/secret-protection.md`**
  - Add the platform email integration credential to the protected credential families, noting it is bound to platform settings rather than to a tenant or a tenant record.
  - Confirm in the guarantee that it is never returned to any client, is preserved when a form is saved without re-entering it, and is covered by the audit's enumeration of credential-bearing locations.

- **Cross-cutting (pending `platform-user-password-reset` spec delta)**
  - When that change's spec delta is applied, replace its root-tenant-channel delivery design with a dependency on the platform email integration, and remove its "designate a root-tenant channel" operator obligation in favour of "configure the platform email integration".
  - Add that completing a password reset never bypasses verification: an unverified account remains unable to sign in, and the reset completion surface points to verification with a resend.
  - Keep its reset and change flow requirements intact and visibly separate: this change carries the mail, not the flow.
  - Wherever credential mail is described, keep the two account kinds distinguished: federated credentials and addresses belong to the identity provider; platform-issued credentials and addresses belong to Parthenon.
  - Do not introduce provider protocol details, message formats, templating internals, or storage specifics in master product docs; describe sender, availability, consumers and honest degradation only.
