# Notification Integration

## Overview
Notification Integration enables Parthenon agents, SOPs, and platform workflows to deliver timely, actionable messages to users and teams across multiple external channels. Platform administrators configure the available channels and recipient groups; agents and SOPs address notifications by recipient group slug, and the platform resolves delivery across all channels assigned to that group. Every notification attempt is logged for audit.

## Who Uses It
- **Platform Administrators**: Configure notification channels and recipient groups; monitor delivery logs
- **SOP Authors**: Define notification steps within agent workflows, targeting groups by slug
- **Agent Runtime**: Executes SOPs and triggers notifications via the `send_notification` tool
- **Support / Operations Teams**: Receive actionable alerts and updates through their preferred channels
- **Platform Admins**: Configure and test the platform email integration that carries account-lifecycle mail; no tenant administrator owns or can change it

## Platform Email Integration (Platform Lifecycle Mail)

Email delivery has two distinct scopes. Tenant notification channels (below) serve agent, SOP and manual notifications and belong to a workspace. Alongside them, the platform holds **one platform-scoped email integration**, configured by platform admins in platform settings, which is the single authoritative sender for platform-level mail: account-verification messages at self-serve registration, password-reset mail, the password-changed notice, and the operator's own test send. The two scopes never substitute for one another.

- **One integration, operator-owned.** A single integration is in force at a time, with one sender identity, chosen from the email families the platform already supports (an SMTP relay or an email API provider). It is configured once and used by every platform-level consumer.
- **Not a notification channel.** Platform email is not tenant-owned, is never resolved from a tenant, and does not appear in any tenant's channel list or delivery log. Tenant administrators can neither see nor change it, and keep full authority over their own channels.
- **Available in both tenancy modes.** Platform mail behaves identically with multi-tenancy on or off, because it depends on no tenant.
- **Honest availability.** The integration reports one of four states a non-specialist can act on: **not configured**, **configured but not yet verified**, **working** (with the time of the last successful send), and **failing** (with the time and reason of the last failure). "Configured" is never presented as "working" — status only becomes working after a real send.
- **Test send.** An operator can send a test message to an address of their choosing and is told plainly whether it sent or failed, with the provider's reason on failure; the outcome updates the integration's status and last-test time.
- **Platform delivery record.** Every platform email attempt — verification, password reset, password-changed notice, or test — is recorded once with its consumer, recipient address, outcome, timestamp and failure reason, so support can answer "did it send, and why not?" without reading logs. A record never contains a credential, message body, link or token.
- **Protected credential.** The integration's credential (relay password or API key) is a protected secret of the platform scope: unreadable at rest, bound to the platform settings record rather than to a tenant, never returned to any client, and shown only as configured (see [Secret Protection](secret-protection.md)).
- **Honest degradation.** When the integration is not configured or failing, email-dependent steps say so plainly and identically to every visitor, never claiming a message was sent or an address verified; nothing else in the platform degrades.

### Platform Email Acceptance Criteria

- A platform admin can configure exactly one platform email integration, with a sender identity and the provider-required settings; missing or invalid input is rejected with a specific message and nothing is saved half-configured.
- The integration surface shows its provider family, sender address, a credential configured indicator, and its current availability state; reopening it pre-populates every non-secret setting and preserves the stored credential when the credential field is left untouched.
- A replaced or removed credential is never echoed back on any surface, and disabling or removing the integration returns it to **not configured**, after which a new integration can be configured from scratch.
- A test send reports the true outcome and failure reason, and the status changes only after a real send.
- Every configuration change, test send, disable and removal is recorded with actor, time and outcome; no record contains a credential value or fragment.
- Tenant administrators and tenant users cannot see or change the integration; an attempt is refused with a clear permission message and reveals nothing about the configuration.
- After saving, testing, disabling or removing from the integration dialog, the platform settings surface reflects the new state without a manual page reload.

## Notification Channels

Four channel types are supported. Each channel is configured independently with its own credentials and settings.

| Channel Type | Description |
|---|---|
| **SMTP Email** | Delivers via an SMTP relay (supports STARTTLS and SMTPS) |
| **Email API** | Delivers via an external email API provider (e.g., SendGrid, Mailgun) |
| **Webhook** | HTTP POST to a configured endpoint; supports HMAC signing for verification |
| **Instant Messenger** | Delivers to Microsoft Teams or Slack using their respective webhook/connector formats |

Secret credentials (passwords, API keys, signing secrets) for each channel are tenant secrets: unreadable at rest, bound to the owning tenant and channel, and resolved only at the moment of dispatch. They are never returned — a channel shows only whether its credentials are configured (see [Secret Protection](secret-protection.md)).

## Recipient Groups

A recipient group is a named, addressable audience that can be assigned one or more notification channels.

- Groups have a **display name** and a unique **slug** (auto-generated from the name)
- Agents and SOP instructions target a group by **slug** — the platform resolves all assigned channels and delivers to each
- One group may use multiple channels simultaneously (e.g., email + Slack)
- One channel may be shared across multiple groups

Administrators manage groups through the **Recipient Groups** admin page. The page displays a slug reminder for SOP authors: the `send_notification` and `get_recipient_group` tools use the group slug as their parameter, not the display name.

## Agent and SOP Notification

Agents and SOPs trigger notifications by calling the `send_notification` tool with:
- **Recipient group slug** — identifies the target audience
- **Message content** — the notification body to deliver

The platform records the source of each notification (`AGENT`, `SOP`, or `MANUAL`) alongside the session or SOP identifiers, providing a full audit trail from the instruction to the delivery attempt.

## Admin Management

Administrators manage the notification system through three dedicated admin pages:

- **Notification Channels** — Create, edit, and delete channel configurations; test-send to verify credentials
- **Recipient Groups** — Create, edit, and delete groups; assign/remove channels from a group; view channel count per group
- **Notification Log** — Browse all delivery attempts with filtering by status, date, and group; click any row for full delivery detail

Channels and recipient groups can also be created and adjusted conversationally through the [Control Center Assistant](control-center-assistant.md), at parity with these pages and under the same permissions and approval step. Delivery logs are read-only in conversation: they can be reported but never altered. Channel credentials follow the platform's protected-secret indicators — the assistant relays configured / not-configured and never displays a value.

## Delivery Audit

Every channel delivery attempt is recorded as an immutable log entry with:
- Source type and identifier (SOP, agent session, or manual trigger)
- Recipient group and channel used
- Delivery status: `DELIVERED` or `FAILED`
- Error detail on failure
- Timestamp of request and delivery

Partial failures (one channel fails, others succeed) are recorded individually — a group notification never silently drops a channel.

## Intervene Request Notifications

When an agent calls `system____human_intervene`, two new notification trigger types are emitted:

- **`intervene_request_created`** — Fired when a new intervene request is persisted; notification body includes the agent name, request reason, and execution link
- **`intervene_request_responded`** — Fired when an operator responds to a pending request; notification body includes the response value and operator name

These triggers follow the same dispatch pattern as existing notification types and can be routed through any configured channel (email, Slack, Teams, webhook).

## Acceptance Criteria
- Admin can create, edit, and delete notification channels for all four channel types
- Admin can configure channel-specific credentials protected at rest and bound to the tenant; credentials are never exposed in responses — only a configured / not-configured indicator — and a replaced credential is never echoed back
- Admin can create, edit, and delete recipient groups; each group can be assigned one or more channels
- Admins can perform a test send from any channel's edit view
- SOP authors can reference recipient groups by slug in SOP instructions
- Agents can trigger notifications by calling the `send_notification` tool with a group slug
- Notifications are delivered to all channels assigned to the target group; a failure on one channel does not block others
- Every delivery attempt is logged with source, status, and error detail
- Delivery log is filterable and accessible from the admin UI
- Notification channels and recipient groups can be created and changed conversationally at parity with the admin pages, with every change previewed and approved first; delivery logs remain read-only in conversation and channel credentials are only ever reported as configured

## Out of Scope
- In-app (UI) notification banners or popups for end users
- SMS or voice call channels
- End-user self-service notification preferences
- Custom message templates or branding
- Bulk marketing or promotional messaging

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), notification channels, recipient groups, and delivery logs are tenant-owned; dispatch resolves the calling tenant's own recipient group, `get_recipient_group` returns only the bound tenant's groups, and the legacy global "shared" group slot no longer exists on the data plane. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
