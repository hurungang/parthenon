# Notification Integration

## Overview
Notification Integration enables Parthenon agents, SOPs, and platform workflows to deliver timely, actionable messages to users and teams across multiple external channels. Platform administrators configure the available channels and recipient groups; agents and SOPs address notifications by recipient group slug, and the platform resolves delivery across all channels assigned to that group. Every notification attempt is logged for audit.

## Who Uses It
- **Platform Administrators**: Configure notification channels and recipient groups; monitor delivery logs
- **SOP Authors**: Define notification steps within agent workflows, targeting groups by slug
- **Agent Runtime**: Executes SOPs and triggers notifications via the `send_notification` tool
- **Support / Operations Teams**: Receive actionable alerts and updates through their preferred channels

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

## Out of Scope
- In-app (UI) notification banners or popups for end users
- SMS or voice call channels
- End-user self-service notification preferences
- Custom message templates or branding
- Bulk marketing or promotional messaging

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), notification channels, recipient groups, and delivery logs are tenant-owned; dispatch resolves the calling tenant's own recipient group, `get_recipient_group` returns only the bound tenant's groups, and the legacy global "shared" group slot no longer exists on the data plane. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
