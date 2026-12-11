# Results, Scheduling & Notifications — Entities

[← Data model overview](../../overview.md)

All entities below carry a **mandatory tenant binding**: every row belongs to exactly one tenant (when multi-tenancy is disabled, everything binds to the root tenant — never tenant-less). Retrieval, dispatch, and query paths match the exact calling tenant only; there is no shared/global slot and no fallback. The **Platform Email** section is the one deliberate exception: those records are platform-scoped and carry no tenant.

> **Schedules:** cron schedules and their execution history (`ScheduledJob`, `JobExecution`) are shown here for relationship context; the **Scheduling** module ([`../scheduling/entities.md`](../scheduling/entities.md)) is their authoritative home, including business rules and status transitions.

```mermaid
erDiagram
    ResultRecord {
        uuid id
        uuid agent_type_id
        uuid agent_instance_id
        string title
        string content_type
        json payload
    }
    DecisionExecutionResult {
        uuid id
        uuid tenant_id "mandatory; append-only history, always tenant-filtered"
        uuid decision_tool_id
        uuid conversation_session_id "nullable"
        json input_state_snapshot
        json answers "per question: typed value, probabilities, confidence"
        enum outcome "act | confirm | escalate"
        enum status "completed | failed"
        string error_message
        string provider_model
        datetime created_at
    }
    ScheduledJob {
        uuid id
        uuid tenant_id "mandatory at creation; unique name per tenant"
        string name
        string cron_expression
        enum target_type
        uuid target_id "same tenant"
        uuid scheduled_by_user_id "nullable; FK -> Identity (schedule creator)"
        enum status
    }
    JobExecution {
        uuid id
        uuid job_id
        enum status
        string error
        datetime started_at
        datetime finished_at
    }
    Identity {
        uuid id
        string subject
        string display_name
    }
    NotificationChannel {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        enum channel_type
        boolean is_active
    }
    ChannelProperty {
        uuid id
        uuid channel_id
        string key
        string encrypted_value "protected at rest; tenant-bound through its channel"
        boolean is_secret "governs disclosure only — never returned in clear"
    }
    RecipientGroup {
        uuid id
        uuid tenant_id "mandatory; name and slug unique per tenant"
        string name
        string slug
        boolean is_active
    }
    GroupChannelMapping {
        uuid id
        uuid group_id
        uuid channel_id "same tenant"
    }
    NotificationLog {
        uuid id
        uuid tenant_id "mandatory"
        uuid group_id
        uuid channel_id
        enum source_type "SOP, AGENT, MANUAL"
        enum status "PENDING, DELIVERED, FAILED"
    }

    DecisionTool ||--o{ DecisionExecutionResult : "produces"
    ConversationSession |o--o{ DecisionExecutionResult : "records"
    ScheduledJob ||--o{ JobExecution : "triggers"
    Identity ||--o{ ScheduledJob : "scheduled by"
    NotificationChannel ||--o{ ChannelProperty : "configured via"
    NotificationChannel ||--o{ GroupChannelMapping : "assigned to"
    RecipientGroup ||--o{ GroupChannelMapping : "delivered via"
    RecipientGroup ||--o{ NotificationLog : "notified in"
    NotificationChannel ||--o{ NotificationLog : "sent through"
```

**Sources**: `backend/app/db/models/results.py`, `backend/app/db/models/scheduling.py`, `backend/app/db/models/notifications.py`, `backend/app/db/models/decision_tools.py`, `backend/app/db/models/identity.py`

| Entity | Description |
|--------|-------------|
| **ResultRecord** | A structured output saved by an agent or SOP via the `save_data` tool; accessible through the result repository. |
| **DecisionExecutionResult** | Append-only audit record of each decision-tool execution: input state snapshot, per-answer-key typed answers with probabilities and confidence (keys mirror the tool's answer contract), and the computed gate outcome (`act` / `confirm` / `escalate`). Scoped to the owning tenant of the decision tool. |
| **ScheduledJob** | A cron-based schedule that triggers an agent execution; **tenant-bound at creation**, and dispatch never falls back through `job → agent type` chains across tenants — each job executes under its owning tenant's context. |
| **JobExecution** | A record of a single run of a ScheduledJob; inherits tenant scope via its parent job. |
| **NotificationChannel** | A configured outbound destination for notifications; type is one of: email, Slack, Teams, or webhook. Name unique per tenant. |
| **RecipientGroup** | A named, tenant-bound audience; agents and SOPs target a group by `slug`, resolved within the calling tenant only (name and slug unique per tenant). |
| **GroupChannelMapping** | Many-to-many association between recipient groups and channels; both sides share the same tenant. |
| **NotificationLog** | Immutable, tenant-attributed delivery record per channel attempt, including delivery outcome and error detail. |

**Channel property protection:** every property value is stored as a protected envelope bound to the owning channel's tenant — `is_secret` is a **business attribute about disclosure**, not a claim about storage. A secret property is never returned in clear and surfaces only as *configured*; a non-secret property is returned as a readable value. Both are protected at rest.

**Result reading:** only **typed** results produce a dedicated output record (`AgentOutput`, Agents module); text, markdown and JSON results are read from the agent session's **result envelope** (declared result type, payload and validation status), so not every result has an output row.

**Dispatch tenant binding:** notification dispatch resolves the recipient group and its channel mappings within the calling tenant only. The global NULL-tenant "shared slot" is no longer a dispatch target, and channel lookup by id also verifies tenant containment.

## Platform Email (platform-scoped — not a notification channel)

Account lifecycle mail — registration verification, password reset, password-changed
notice and operator test sends — is sent by **one platform-scoped integration**, not by a
tenant notification channel. It happens **before any workspace exists** or while one
account spans several workspaces, so this family carries **no tenant reference** and is
never reachable through a tenant-scoped read path. It works identically with
multi-tenancy on or off.

```mermaid
erDiagram
    PlatformEmailIntegration {
        uuid id
        string singleton_key "fixed sentinel; at most one integration row"
        enum provider_family "smtp | sendgrid | resend — same families as tenant channels"
        string sender_address "From address for all platform mail"
        string sender_name
        boolean enabled "operator switch; independent of the tenancy switch"
        datetime last_tested_at
        datetime last_success_at
        datetime last_failure_at
        string last_failure_reason "provider reason only; never a credential"
        uuid updated_by_id "platform admin who last changed it"
        datetime created_at
        datetime updated_at
    }
    PlatformEmailIntegrationProperty {
        uuid id
        uuid integration_id
        string key "one row per configuration key"
        string encrypted_value "protected under the PLATFORM scope; no tenant"
        boolean is_secret "disclosure only, not a storage claim"
        datetime created_at
        datetime updated_at
    }
    PlatformEmailDelivery {
        uuid id
        uuid integration_id "historical; null once the integration is removed"
        enum consumer "registration_verification | password_reset | password_changed | test_send"
        string recipient_address "address the attempt was made to"
        string sender_address "sender in force at send time (null if none)"
        enum status "pending | delivered | failed"
        string error "failure reason; never a body, link, token or credential"
        uuid platform_user_id "nullable; the address may have no account"
        uuid correlation_id "loose reference to the request carried; not a hard dependency"
        datetime created_at
        datetime delivered_at
    }
    PlatformUser {
        uuid id
        string email
    }
    EmailVerificationRequest {
        uuid id
        enum status "pending | used | expired | superseded | revoked"
    }

    PlatformEmailIntegration ||--o{ PlatformEmailIntegrationProperty : "is configured by"
    PlatformEmailIntegration |o--o{ PlatformEmailDelivery : "carries sends for (retained after removal)"
    PlatformUser |o--o{ PlatformEmailDelivery : "is the account mail concerns (nullable)"
    EmailVerificationRequest |o..o{ PlatformEmailDelivery : "is carried by (loose correlation)"
```

**Source**: `backend/app/db/models/platform_email_integration.py`
**Source**: `backend/app/db/models/platform_email_delivery.py`

| Entity | Description |
|---|---|
| **PlatformEmailIntegration** | The singleton sender: provider family, sender identity, the operator `enabled` switch and the health facts of the last real send (a test send counts like any other). Its existence *is* the configuration state — there is deliberately **no stored status**. |
| **PlatformEmailIntegrationProperty** | One row per configuration key for the integration (mirrors the tenant `ChannelProperty` shape). Every value is protected at rest under the **platform scope** (no tenant, no tenant parent); `is_secret` states disclosure policy only. Removing the integration destroys its properties and the credential. |
| **PlatformEmailDelivery** | Immutable, **metadata-only** evidence of one send attempt: consumer, recipient, sender, outcome, failure reason and a loose correlation id. There is no body, subject, link, token or credential column anywhere. |

**Availability is derived, never stored** — the four-value vocabulary is computed from
`enabled` plus recorded attempt outcomes: **not configured** (no row, or disabled) /
**configured — not yet verified** (no successful send ever) / **working** (latest terminal
attempt succeeded) / **failing** (latest terminal attempt failed; at equal timestamps the
failure wins). Only terminal attempts count. Registration and verification-resend are
offered only when the integration can send, so this must stay a computation — a stored
status field would let a state be asserted that no attempt earned.

**Boundary — why these are not notification records:**

- Not a `NotificationChannel`: there is no channel row, no recipient group mapping, and no tenant to own it.
- Not in `NotificationLog`: that entity's tenant and channel references are mandatory and its body is mandatory text — a rendered platform mail would be a second copy of a verification or reset credential at rest. The platform `consumer` vocabulary (`registration_verification` / `password_reset` / `password_changed` / `test_send`) is its own taxonomy, not a tenant source type.
- **Delivery evidence outlives the configuration:** removing the integration clears `integration_id` to a historical null while past records stay readable, so "we sent it at the time" remains answerable after a re-configuration.
- Delivery records are append-only; the only permitted change is `pending → delivered` / `failed` with time and reason. Password-lifecycle evidence (consumer `password_reset` / `password_changed`) lives here too, which is why no password mail, body or token is stored in any tenant record.
- The integration is invisible to tenants: it is never listed in a tenant's channel set, adopted by, or exported to a tenant.

## Script Execution & LLM Mock Recording Entities

Per-execution provenance for scripted workflow runs and test-infrastructure
recordings of LLM interactions. Both are Control-Center-owned; Agent Runtime
writes them via CC REST APIs only.

```mermaid
erDiagram
    AgentJob ||--o{ ScriptExecutionRecord : "ran within"
    ScriptExecutionRecord ||--o{ FallbackEvent : "falls back via"
    ScriptVersion |o--o{ ScriptExecutionRecord : "executed as"
    AgentJob ||--o{ LLMMockRecording : "recorded within"
    ScriptVersion {
        string version_label
    }
    ScriptExecutionRecord {
        uuid session_id "AgentJob the run belongs to"
        uuid script_version_id
        enum outcome "success | validation_failure | fell_back | partial_failure"
        int tokens_saved_actual "measured vs reference LLM run"
        boolean sandbox_termination "cap safe-kill occurred"
        text sandbox_violation_detail "one-line human-readable"
    }
    FallbackEvent {
        enum trigger_reason "incl. sandbox_violation, resource_limit_exceeded"
        enum resulting_action
    }
    LLMMockRecording {
        string recording_key "deterministic match key at replay"
        string model_identifier
        enum interaction_kind "agent_loop | semantic_bridge | decision_step"
        json request_payload "prompt + structure only, never credentials"
        json response_payload
        json usage_metadata
    }
```

**Source**: `backend/app/db/models/script_execution.py` — ScriptExecutionRecord
**Source**: `backend/app/db/models/llm_mocking.py` — LLMMockRecording

| Entity | Description |
|--------|-------------|
| **ScriptExecutionRecord** | One row per scripted execution (whole-script or script-segment run) within an AgentJob. Records the outcome (`success`, `validation_failure`, `fell_back`, or `partial_failure` — the last reserved for a semantic error report inside an otherwise successful tool envelope; the value exists but automatic detection is not yet implemented), the script version served, **measured** `tokens_saved_actual` (real tokens avoided versus the reference LLM run — the legacy `tokens_saved_estimate` remains only on historical rows), and sandbox failure provenance: `sandbox_termination` marks cap safe-kills and `sandbox_violation_detail` carries a one-line human-readable reason (no truncated JSON blobs). Tenant-scoped (`SET NULL`). |
| **LLMMockRecording** | A recorded LLM request/response pair captured in record mode for deterministic replay and prompt assertions in tests. Keyed by `recording_key` (deterministic hash of the request); identical inputs replay identically. Test-infrastructure data: written only in test/recording modes, related to the capturing AgentJob/session but unrelated to ScriptVersion, and carries **prompt + response + usage only — never API keys or identity tokens**. Tenant-scoped (`SET NULL`). |
