# Module: notifications — Tech Spec

## Overview

The Notification module provides a multi-channel outbound notification system. Administrators configure notification channels (SMTP email, Email API providers, Webhooks, Instant Messengers) and recipient groups; agents and SOPs trigger notifications by calling `system____send_notification` with a group slug and message body. The platform resolves all channels assigned to the group, dispatches in parallel, and records a `NotificationLog` entry per channel attempt. Partial failures do not block remaining channels.

All sensitive channel properties (API keys, SMTP passwords, webhook signing secrets) are protected at rest with tenant-bound AES-256-GCM envelopes (see the [security module](../security/tech-spec.md)) and decrypted only at dispatch time. Secret properties are exposed only as a configured/not-configured indicator — never as a value or an ambiguous `null`.

The module also owns the **platform-scoped email integration** used for account-lifecycle mail (verification, password reset, password-changed notices). It is a tenant-less singleton with its own protected configuration, dispatcher and delivery record, and it deliberately bypasses the tenant channel/group path (see below).

---

## Key Components

### Backend — Data Layer

| Component | Description |
|-----------|-------------|
| `NotificationChannel` | ORM model for a configured outbound destination. `channel_type` enum: `SMTP`, `EMAIL_API`, `WEBHOOK`, `MESSENGER`. |
| `ChannelProperty` | Key-value configuration per channel. `is_secret=True` properties are envelope-protected; responses return a configured indicator, never the value. |
| `RecipientGroup` | Named addressable audience with a unique `slug`. Agents reference groups by slug. |
| `GroupChannelMapping` | Many-to-many association between recipient groups and channels. |
| `NotificationLog` | Immutable delivery record per channel attempt. Tracks `source_type` (`SOP`, `AGENT`, `MANUAL`), status (`PENDING`, `DELIVERED`, `FAILED`), and error detail. |
| `NotificationRepository` | Async database operations for all notification entities. Never performs encryption. |

**Source**: `backend/app/db/models/notifications.py`

### Backend — Service Layer

| Component | Description |
|-----------|-------------|
| `BaseChannelProvider` | Abstract base class defining the `send(recipients, subject, body, properties)` async interface and `ChannelDeliveryResult` dataclass. All providers implement this interface. |
| `SMTPChannelProvider` | Sends via Python `smtplib` (wrapped in `asyncio.to_thread`). Reads `smtp_host`, `smtp_port`, `smtp_username`, `smtp_password`, `from_address`, `use_tls` from decrypted channel properties. |
| `ResendChannelProvider` | Sends via Resend email API. Reads `api_key`, `from_address` from decrypted channel properties. |
| `SlackWebhookChannelProvider` | HTTP POST to Slack incoming webhook. Reads `webhook_url`. Formats Slack Block Kit payload. |
| `TeamsWebhookChannelProvider` | HTTP POST to Microsoft Teams incoming webhook. Reads `webhook_url`. Formats Teams adaptive card payload. |
| `DeliveryTracker` | Records `NotificationLog` entries via `NotificationRepository`. Emits `notifications.sent.total` counter and `notification_delivery_duration_seconds` histogram to OpenTelemetry, labelled by `channel_type` and `status`. |
| `NotificationService` | Top-level orchestrator. Resolves recipient group by slug, loads channel configs, decrypts secrets via `CredentialVault`, selects the appropriate provider, coordinates dispatch, records results. Continues to remaining channels on partial failure. Exposes `test_channel()` for admin test-send. |

**Source**: `backend/app/services/notifications/`

### Backend — MCP Tool Registration

| Component | Description |
|-----------|-------------|
| `handle_send_notification` | `system____send_notification` handler: validates caller RBAC and calls `NotificationService.send_to_group` (`backend/app/services/notifications/mcp_tool.py`) |
| `handle_get_recipient_group` | `system____get_recipient_group` handler: returns group display name, description and assigned channel types (`backend/app/services/notifications/mcp_tool.py`) |
**Source**: `backend/app/services/notifications/mcp_tool.py`

### Backend — API Layer

| Component | Description |
|-----------|-------------|
| `NotificationRouter` | FastAPI router at `/api/v1/notifications`. Endpoints for channel CRUD, channel test-send, recipient group CRUD, manual send, and delivery log query. All handlers require `RT_NOTIFICATION` permission. |

**Source**: `backend/app/api/v1/notifications.py`

### Frontend — Service & Hooks

| Component | Description |
|-----------|-------------|
| `notificationService.ts` | Typed async functions for all notification REST endpoints. Single source of truth for API calls in notification pages. |
| `useNotificationChannels` | React Query hook. Exposes `channels: NotificationChannelRead[]`, `isLoading`, `error`, `refetch`. |
| `useRecipientGroups` | React Query hook. Exposes `groups: RecipientGroupRead[]`, `isLoading`, `error`, `refetch`. |

**Sources**: `frontend/src/services/notificationService.ts`, `frontend/src/hooks/useNotificationChannels.ts`, `frontend/src/hooks/useRecipientGroups.ts`

### Frontend — Pages

| Component | Description |
|-----------|-------------|
| `ChannelListPage` | Admin page for listing, creating, editing, and deleting notification channels. Opens `ChannelFormDialog` for create/edit. |
| `ChannelFormDialog` | MUI Dialog for channel create/edit. Renders dynamic property fields based on `channel_type` selection. Includes Test Send in edit mode. |
| `RecipientGroupListPage` | Admin page for listing, creating, editing, and deleting recipient groups. Shows channel count per group. Includes an info banner reminding SOP authors to use the group **slug** (not display name) when referencing `send_notification` or `get_recipient_group` tools. |
| `RecipientGroupFormDialog` | MUI Dialog for recipient group create/edit. Auto-populates slug from name. Includes inline channel assignment management. |
| `NotificationLogPage` | Paginated admin page for browsing `NotificationLog` entries. Filterable by status, date range, and group. Row click shows delivery detail in a drawer. |

**Sources**: `frontend/src/pages/notifications/`

---

## Platform email integration (platform-scoped sender)

A **second, platform-scoped sender** sits beside the tenant channels: account-lifecycle mail (registration verification, password reset, password-changed notice, operator test send) must reach a user before any tenant context exists and for accounts that may span workspaces. It is a singleton configuration owned by platform admins, not a designated channel.

| Aspect | Behaviour |
|--------|-----------|
| Configuration | One `PlatformEmailIntegration` row (provider family `smtp` / `sendgrid` / `resend`, sender identity, operator `enabled` switch, health timestamps) plus protected per-key property rows. No `NotificationChannel`, no recipient group, no `PlatformSetting` key |
| Credential | Every property value is an envelope under the platform secret scope; only the vault decrypts, and only inside the dispatcher. Responses carry a per-key *configured* indicator |
| Delivery evidence | `PlatformEmailDelivery` — one metadata-only row per attempt (consumer, recipient, sender, outcome, timestamps, reason). No body, link, token or credential column |
| Availability | Derived, never stored: `not_configured` (no row or disabled) → `working` / `failing` from the latest terminal attempt → `configured_unverified`. A pending attempt proves nothing; on equal terminal timestamps the failed attempt wins; attempts made while no integration existed are excluded |
| Admission | The same derived fact gates self-serve registration (open only when configured, enabled and not failing) — see [platform accounts](../multi-tenancy/platform-accounts.md) |
| Dispatch | `PlatformMailDispatcher.send` resolves the singleton, decrypts for that call, sends once through the existing provider class, opens/closes one delivery record and updates health facts. Every failure becomes a typed outcome (`sent` / `unconfirmed` / `unavailable` / `failed`); callers never pre-assert success |
| Route ordering | The email-integration router registers **before** the generic `/platform/settings/{key}` router, or `email-integration` is swallowed as a setting key |
| Permission | Reuses `platform::settings` (read for the view and delivery record, manage for save/disable/remove/test-send). No new resource type, no new setting key, no availability cache |
| UI | Integration card, provider-family dialog, test-send dialog, remove/disable confirmation and delivery-record table, hosted on the platform settings page |

---

## API Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/notifications/channels` | List all configured notification channels |
| `POST` | `/api/v1/notifications/channels` | Create a notification channel |
| `PUT` | `/api/v1/notifications/channels/{channel_id}` | Update a channel configuration |
| `DELETE` | `/api/v1/notifications/channels/{channel_id}` | Delete a channel |
| `POST` | `/api/v1/notifications/channels/{channel_id}/test` | Send a test notification via the channel |
| `GET` | `/api/v1/notifications/groups` | List all recipient groups |
| `POST` | `/api/v1/notifications/groups` | Create a recipient group |
| `PUT` | `/api/v1/notifications/groups/{group_id}` | Update a recipient group |
| `DELETE` | `/api/v1/notifications/groups/{group_id}` | Delete a recipient group |
| `POST` | `/api/v1/notifications/send` | Manual send to a recipient group |
| `GET` | `/api/v1/notifications/log` | Query delivery log (paginated, filterable) |
| `GET` | `/api/v1/platform/settings/email-integration` | Read the singleton platform sender view (configured indicators + derived availability) |
| `PUT` | `/api/v1/platform/settings/email-integration` | Create/update/disable the singleton; an omitted credential is preserved |
| `DELETE` | `/api/v1/platform/settings/email-integration` | Remove the integration and destroy its credential; historical deliveries survive |
| `POST` | `/api/v1/platform/settings/email-integration/test-send` | Send one real test message and return the true outcome |
| `GET` | `/api/v1/platform/settings/email-integration/deliveries` | Read the platform delivery record (newest first, filterable, paged) |

---

## Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `NotificationChannel` | model | ORM model: channel type, active state, created/updated timestamps | `backend/app/db/models/notifications.py` |
| `ChannelProperty` | model | Key-value config per channel; secret properties stored as scoped envelopes (see [security](../security/tech-spec.md)) | `backend/app/db/models/notifications.py` |
| `RecipientGroup` | model | Named audience with unique slug | `backend/app/db/models/notifications.py` |
| `GroupChannelMapping` | model | Many-to-many: group ↔ channel | `backend/app/db/models/notifications.py` |
| `NotificationLog` | model | Immutable delivery record per channel attempt | `backend/app/db/models/notifications.py` |
| `NotificationRepository` | class | All async DB operations for notification domain | `backend/app/services/notifications/repository.py` |
| `BaseChannelProvider` | class | Abstract provider interface; `ChannelDeliveryResult` dataclass | `backend/app/services/notifications/providers/base.py` |
| `SMTPChannelProvider` | class | SMTP delivery via smtplib + asyncio.to_thread | `backend/app/services/notifications/providers/smtp.py` |
| `ResendChannelProvider` | class | HTTP-based email API via Resend; reads `api_key` and `from_address` | `backend/app/services/notifications/providers/resend.py` |
| `SlackWebhookChannelProvider` | class | HTTP POST to Slack webhook; Slack Block Kit formatting | `backend/app/services/notifications/providers/slack_webhook.py` |
| `TeamsWebhookChannelProvider` | class | HTTP POST to Teams webhook; adaptive card formatting | `backend/app/services/notifications/providers/teams_webhook.py` |
| `DeliveryTracker` | class | Records `NotificationLog` and emits OTEL counter + histogram | `backend/app/services/notifications/delivery_tracker.py` |
| `NotificationService` | class | Orchestrator: resolve group → load channels → decrypt → dispatch → record | `backend/app/services/notifications/notification_service.py` |
| `NotificationRouter` | router | FastAPI router at `/api/v1/notifications`; all endpoints require `RT_NOTIFICATION` | `backend/app/api/v1/notifications.py` |
| `notificationService` | module | Frontend typed API client for all notification endpoints | `frontend/src/services/notificationService.ts` |
| `useNotificationChannels` | hook | React Query hook for channel list | `frontend/src/hooks/useNotificationChannels.ts` |
| `useRecipientGroups` | hook | React Query hook for recipient group list | `frontend/src/hooks/useRecipientGroups.ts` |
| `ChannelListPage` | component | Admin channel list with create/edit/delete | `frontend/src/pages/notifications/ChannelListPage.tsx` |
| `ChannelFormDialog` | component | Channel create/edit dialog with dynamic property fields and test-send | `frontend/src/pages/notifications/ChannelFormDialog.tsx` |
| `RecipientGroupListPage` | component | Admin recipient group list; slug usage reminder banner | `frontend/src/pages/notifications/RecipientGroupListPage.tsx` |
| `RecipientGroupFormDialog` | component | Recipient group create/edit with channel assignment | `frontend/src/pages/notifications/RecipientGroupFormDialog.tsx` |
| `NotificationLogPage` | component | Paginated delivery log with filter and detail drawer | `frontend/src/pages/notifications/NotificationLogPage.tsx` |

### Platform email integration

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `PlatformEmailIntegration` / `PlatformEmailIntegrationProperty` | models | Singleton sender and its per-key property rows (all values protected under the platform scope) | `backend/app/db/models/platform_email_integration.py` |
| `PlatformEmailProviderFamily` / `PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY` | enum / constant | Supported families (`smtp` / `sendgrid` / `resend`) and the singleton sentinel | `backend/app/db/models/platform_email_integration.py` |
| `PlatformEmailDelivery` / `PlatformEmailConsumer` / `PlatformEmailDeliveryStatus` | model / enums | Append-only metadata-only attempt record and its vocabularies | `backend/app/db/models/platform_email_delivery.py` |
| `PlatformEmailIntegrationRepository` | class | Singleton read/upsert/set-enabled/delete, property read/replace (omitted secret preserved) | `backend/app/services/email/platform_email_repository.py` |
| `encrypt_integration_property` / `decrypt_integration_property` / `integration_property_context` | functions | Platform-scope property encryption; decryption only at send time | `backend/app/services/email/platform_email_secrets.py` |
| `PlatformEmailIntegrationService` / `.get_view` / `.save_integration` / `.remove_integration` / `.list_deliveries` | class / methods | Validation per provider family, save/disable/remove, configured indicators, audit | `backend/app/services/email/platform_email_integration_service.py` |
| `PROVIDER_SPECS` / `ProviderSpec` / `PlatformEmailIntegrationView` / `PlatformEmailConfigError` | constants / dataclasses / exception | Required non-secret keys and the secret key per family; read projection and typed field-level validation error | `backend/app/services/email/platform_email_integration_service.py` |
| `PlatformEmailAvailability` / `PlatformEmailAvailabilityView` / `resolve_platform_email_availability` | enum / dataclass / function | The four derived states and the precedence that produces them | `backend/app/services/email/platform_email_availability.py` |
| `is_registration_available` / `require_registration_email_available` / `registration_unavailable_reason` / `RegistrationUnavailableReason` / `REGISTRATION_UNAVAILABLE_MESSAGE` / `RegistrationUnavailableError` | functions / enum / constant / exception | Deployment-level registration admission and its single visitor-facing refusal | `backend/app/services/email/platform_email_availability.py` |
| `PlatformEmailDeliveryService` / `.begin_attempt` / `.complete_attempt` / `PlatformEmailDeliveryAlreadyClosedError` | class / methods / exception | One record per attempt, health-fact write-through, double-close guard | `backend/app/services/email/platform_email_delivery_service.py` |
| `select_platform_email_provider` / `build_provider_properties` / `UnsupportedPlatformEmailProviderError` | functions / exception | Map the family and stored keys onto the existing provider contract, injecting the sender identity | `backend/app/services/email/platform_email_providers.py` |
| `PlatformMailDispatcher` / `.send` / `PlatformMailOutcome` / `PlatformMailOutcomeStatus` | class / method / dataclass / enum | The single outbound platform path and its typed `sent` / `unconfirmed` / `unavailable` / `failed` result | `backend/app/services/email/platform_mail_dispatcher.py` |
| `PlatformEmailIntegrationRouter` / `PlatformEmailIntegrationRead` / `PlatformEmailIntegrationWrite` / `PlatformEmailAvailabilityRead` / `PlatformEmailTestSendRequest` / `PlatformEmailTestSendResponse` / `PlatformEmailDeliveryRead` / `PlatformEmailDeliveryListResponse` | router / schemas | `/platform/settings/email-integration` surface (registered before the generic platform settings router) | `backend/app/api/v1/platform/email_integration.py` |
| `EmailIntegrationCard` / `EmailIntegrationDialog` / `TestSendDialog` / `RemoveIntegrationDialog` / `PlatformDeliveryRecordTable` | components | Availability + actions, provider-family fields, test send, remove/disable confirmation, delivery table | `frontend/src/components/platform/` |
| `platformEmailApi` (`getPlatformEmailIntegration`, `savePlatformEmailIntegration`, `removePlatformEmailIntegration`, `sendPlatformEmailTest`, `listPlatformEmailDeliveries`) | module | Typed integration, test-send and delivery-record client with field-error extraction | `frontend/src/api/platformEmailApi.ts` |
| `PlatformSettingsPage` | component | Hosts the integration card, test send and delivery record beside the tenancy switch | `frontend/src/pages/platform/PlatformSettingsPage.tsx` |
| `SMTPChannelProvider` / `SendGridChannelProvider` / `ResendChannelProvider` / `BaseChannelProvider` | classes | Existing providers and contract reused unchanged by the platform seam | `backend/app/services/notifications/providers/` |
| `test_platform_email_integration_api` / `test_platform_email_secrets` / `test_platform_email_permissions` / `test_platform_email_schema` | tests | Settings surface, singleton semantics, platform-scope protection, permission gating, real schema | `backend/tests/api/v1/test_platform_email_integration_api.py`, `backend/tests/core/test_platform_email_secrets.py`, `backend/tests/security/test_platform_email_permissions.py`, `backend/tests/db/test_platform_email_schema.py` |
| `EmailIntegrationCard` / `EmailIntegrationDialog` / `PlatformSettingsPage` / `PlatformEmailAvailabilityNotice` suites | frontend tests | Integration UI, validation and availability messaging | `frontend/src/__tests__/` |
| `platform-email.spec.ts` / `platform-email.real-backend.spec.ts` | E2E tests | Operator email settings incl. a real-backend run | `e2e/tests/` |
