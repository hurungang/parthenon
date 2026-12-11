# Operations Modules Test Plan

## What to Test
- **Scheduling**: Cron trigger accuracy, job execution recording, missed-fire handling; permission enforcement (`scheduling:read`, `scheduling:create`)
- **Conversation Store**: Persistence of all turn types, queryability, ordering; permission enforcement (`conversation:read`)
- **Result Repository**: read-only browsing and retrieval of final results, which arrive through the completion envelope (agents invoke no save step); permission scoping (`result:read`). Negative coverage: `save_result` is absent from the bound tool context and a run that saves nothing intermediate still yields exactly one final result.
- **Notification System**: Full channel CRUD and delivery for all four channel types (SMTP, EMAIL_API, WEBHOOK, MESSENGER); recipient group CRUD and channel assignment; agent `system____send_notification` tool call flow; delivery log (`NotificationLog`) creation and query; partial failure handling (one channel fails, remaining channels still attempted); permission enforcement (`RT_NOTIFICATION`)
- **Observability**: OTEL trace emission, span correlation, metric export, log correlation fields

## Critical Scenarios

- **WHEN** a schedule's cron time arrives, **THEN** the scheduled agent run is dispatched and a job record is created.
- **WHEN** an agent run completes, **THEN** exactly one final result is readable from the Result Repository regardless of how many intermediate `save_data` calls it made; **WHEN** any run's bound tool context is inspected, **THEN** `save_result` is absent and `save_data` is present.
- **WHEN** an agent triggers `system____send_notification` with a group slug, **THEN** a `NotificationLog` entry is created per assigned channel with per-channel delivery status.
- **WHEN** one notification channel fails, **THEN** delivery continues to the remaining channels.
- **WHEN** notification `source_type` is tool-triggered, **THEN** it is recorded as `AGENT`; **WHEN** UI-triggered, **THEN** `MANUAL`.
- **WHEN** a channel credential is written, **THEN** every property value is protected at rest, delivery decrypts
  only inside Control Center, non-secret values still render as values, and secret values appear only as a
  configured indicator.
- **WHEN** a user without `scheduling:read` requests `GET /api/v1/schedules`, **THEN** 403 is returned.
- **WHEN** a user without `conversation:read` requests `GET /api/v1/conversations`, **THEN** 403 is returned.
- **WHEN** a user without `result:read` requests `GET /api/v1/results`, **THEN** 403 is returned.
- **WHEN** OTEL instrumentation is active, **THEN** traces are emitted for the complete execution chain.

## Edge Cases
- Missed cron fire
- Oversized payload submitted to `save_data` → structured error returned to the agent; no partial record persisted
- Channel credential expiry
- Dropped OTEL spans
- Permission revoked between schedule create and next execution
- Notification channel test-send with invalid credentials → returns error detail; channel remains configured

## Notification-Specific Test Coverage

### Channel Management
- Create, read, update, delete for all four channel types; each channel type has distinct required property set
- Secret properties (`is_secret=true`) encrypted at write; never returned in GET/PUT responses
- Test-send per channel type: success and failure cases
- Delete channel that is assigned to a group returns 409

### Recipient Group Management
- Create, read, update, delete recipient groups
- Auto-slug generation from display name; slug must be unique
- Assign channel to group; remove channel from group; channel count updates in list response
- Two groups can share the same channel

### Notification Delivery
- `POST /api/v1/notifications/send` with valid group slug → one `NotificationLog` per assigned channel
- Delivery continues to remaining channels when one fails (`FAILED` log entry does not block others)
- `source_type` correctly set for each trigger method
- `NotificationLog` query endpoint returns entries filterable by status, date, and group

### MCP Tool Integration
- `system____send_notification` callable with `group_slug` and `body`; caller RBAC validated
- `system____get_recipient_group` returns group metadata for valid slug; 404 for unknown slug
- `source_type=AGENT` recorded in `NotificationLog` for tool-triggered sends

### Backend Integration Tests (Real Database Required)
- Test setup runs `alembic upgrade head`; verifies all five notification tables exist via `information_schema`
- Constraint tests: duplicate `GroupChannelMapping` entry returns 409; channel FK integrity on `NotificationLog`

## Test File References
- `backend/tests/unit/test_scheduling.py`, `e2e/tests/scheduling.spec.ts`
- `backend/tests/unit/test_conversation_store.py`, `e2e/tests/conversations.spec.ts`
- `backend/tests/unit/test_result_store.py`, `e2e/tests/results.spec.ts`
- `backend/tests/unit/test_notifications.py` — channel provider unit tests, NotificationService orchestration, DeliveryTracker
- `backend/tests/integration/test_notification_api.py` — full API + DB integration tests
- `e2e/tests/notifications/channel-management.spec.ts`, `e2e/tests/notifications/recipient-group-management.spec.ts`, `e2e/tests/notifications/notification-sending.spec.ts`, `e2e/tests/notifications/real-backend-integration.spec.ts`
- `e2e/tests/observability.spec.ts`
- `e2e/tests/permission-errors.spec.ts` — structured 403 error rendering across all operations pages

---

## encrypt-tenant-secrets Update — Notifications & Operator Surfaces (2026-12)

Notification channel properties are inside the platform secret-protection guarantee. The full coverage map lives
in [`secret-protection-test-plan.md`](secret-protection-test-plan.md); the operations deltas are:

**Notification channel credentials**
- Every channel property value (secret and non-secret) is stored protected at rest; delivery decrypts only inside
  Control Center. Non-secret values still render as values; a secret returns only a configured indicator, never a
  value or a stored payload.
- Saving a channel without re-entering a secret retains the stored value (omit means unchanged); re-entering
  replaces it; no response echoes it.
- Delivery keeps working after rollout without re-entering credentials; a genuine provider rejection still surfaces
  today's actionable error detail, never a protection error.

**Operator surfaces (no new screens)**
- The `secrets-audit` command enumerates every secret-bearing location, prints only counts/classification and takes
  its exit status as the verdict; `--json` is machine-readable.
- The `secrets-backfill` dry-run classifies exactly as the audit and writes nothing; `secrets-rotate-kek` and
  `secrets-rotate-tenant` support `--dry-run` and `--resume`; `secrets-rotation-status` is read-only. No command
  prints a secret, key or ciphertext.
- Production startup refuses an unsafe key; non-production warns explicitly. See `docs/master/operations/` for the
  runbook.

**Test files (verified present):**
- `backend/tests/unit/test_notification_service.py` — scoped (channel-bound) decryption and delivery fallback.
- `backend/tests/integration/test_notification_api.py` — channel/property response shape with secret values omitted;
  `backend/tests/integration/test_notification_tenant_dispatch.py` — tenant-scoped dispatch.
- `backend/tests/services/test_credential_response_indicators.py` — the `has_value` configured indicator on a
  secret property response.
- `backend/tests/db/test_secret_no_plaintext_db.py` — direct-column sentinel proof for `channel_properties`.
- `backend/tests/services/test_secret_audit.py`, `backend/tests/services/test_secret_backfill.py`,
  `backend/tests/services/test_secret_rotation.py`, `backend/tests/integration/test_secret_operator_cli.py` — the
  operator commands above.
- `backend/tests/unit/test_startup_key_validation.py` — startup refusal/warning.
