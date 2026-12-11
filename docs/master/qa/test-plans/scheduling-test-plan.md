# Scheduling Test Plan

## What to Test

### Schedule CRUD — API
- Admin can create, read, update and delete a schedule; a created schedule is scheduled immediately and carries its scheduler job reference
- The list shows only live schedules; a deleted schedule disappears from it while its history remains
- Unknown schedule identifiers are reported as not found
- Duplicate schedule names are rejected with a clear conflict error
- Every operation is permission-checked and refusals carry the structured resource/action context

### Schedule Pause/Resume Lifecycle — API
- Pausing an active schedule stops future fires and shows the paused state; resuming restores firing
- Pause/resume is idempotent, and acting on a deleted schedule reports it as not found

### Execution History — API
- A schedule with no runs reports an empty history; with runs it reports them newest-first, paginated
- Each history entry exposes its status, error/result detail, start/finish timestamps and the linked agent session
- Unknown schedule identifiers are reported as not found

> Request/response shapes, status codes and the cron/trigger contract are defined in
> `docs/master/technology/modules/scheduling/tech-spec.md`; this plan asserts observable behaviour only.

### Scheduling Engine
- Engine starts and shuts down cleanly; no orphaned APScheduler jobs remain
- `add_job` registers an APScheduler job with the correct cron trigger; `scheduler_job_id` assigned
- `remove_job` removes the job from APScheduler; no-op if job does not exist (no crash)
- `pause_job` / `resume_job` toggles APScheduler job state
- `recover` loads all active schedules from DB on startup and re-registers them with APScheduler
- `recover` handles empty active-schedule list gracefully (no crash)
- Invalid cron expressions raise descriptive validation errors (not 500)
- Engine dispatches via `_dispatch()` which calls `GatewayLifecycleHandler.launch()` to enqueue an AgentJob session through the Communication Hub
- Only `JobTargetType.agent` is supported (SOP targeting was removed); `JobTargetType` enum contains only `agent`

### Frontend — ScheduleManagerPage
- Schedule list renders schedule names, cron expressions, and status labels from the API response
- Title and create button use i18n translation keys (`schedules.title`, `schedules.createSchedule`)
- Create Schedule button triggers a dialog with cron editor (visual picker) and payload editor
- Save in create dialog calls POST API and closes the dialog
- Action buttons (history, pause/resume, delete) render per schedule row
- Full item lifecycle visible: create, read, update, delete all reflected without page reload

### Frontend — CronEditor
- Component renders without crashing; displays preset options and an interactive cron builder
- Preset selection updates the cron expression string
- Preview shows the next intended run time derived from the current expression

### Frontend — PayloadEditor
- Renders with pre-populated key-value pairs when initial payload is provided
- Renders an empty row when no initial value is given
- User can add new parameter rows dynamically
- User can remove existing parameter rows
- Typing in key/value fields triggers `onChange` callback with updated payload object
- Payload serializes correctly in the API request body on save

### Frontend — ExecutionHistory
- Dialog renders when `open=true`; does not render when `open=false`
- Shows a loading state while fetching execution data
- Displays execution records with status, timestamps, and error details
- "View Agent Result" button opens `AgentExecutionDetailsDialog` with linked AgentJob details from the `agent_session` field

### Cross-Cutting
- All new endpoints require authentication; unauthenticated requests rejected
- Permission enforcement across all schedule operations
- i18n string keys used for all UI labels; no hardcoded display strings in components

## Critical Scenarios
- Admin creates a schedule with visual cron editor → schedule appears in list with `active` status
- Admin edits a schedule name → updated name visible in list immediately without page reload
- Admin pauses an active schedule → status changes to `paused`; APScheduler job paused
- Admin resumes a paused schedule → status changes to `active`; APScheduler job resumed
- Admin deletes a schedule → schedule removed from list; re-creating with same name succeeds
- Admin opens execution history for a schedule → table shows runs with status, timestamps, and `agent_session` link
- Schedule fires at its cron time → `JobExecution` record created; dispatch calls `GatewayLifecycleHandler.launch()`
- Control Center restarts → all active schedules re-register with APScheduler and resume firing
- User without `scheduling:read` receives 403 on `GET /api/v1/schedules`
- User without `scheduling:create` receives 403 on `POST /api/v1/schedules`

## Critical Scenarios (WHEN/THEN)

Compact pass/fail statements for the inventory above.

| WHEN | THEN |
|---|---|
| An admin saves a new schedule from the dialog | The schedule appears in the list as active, with its cron expression and next-fire preview, and no manual reload is needed |
| An admin edits a schedule's name | The new name is visible in the list immediately and the stored schedule reflects it |
| An admin pauses and then resumes a schedule | The status alternates paused/active and the schedule stops and resumes firing accordingly |
| An admin deletes a schedule and recreates one with the same name | The deleted entry leaves the list and the recreate succeeds, proving a true removal |
| A schedule's cron time arrives | An execution record is created for that schedule and an agent session is launched |
| An admin opens a schedule's history | The runs are listed newest-first with status, timestamps and a working link to the agent session |
| Control Center restarts | Every active schedule is re-registered and resumes firing; deleted and paused schedules stay out |
| A user without schedule read permission opens the scheduling page | A structured permission denial is shown and no schedule data is rendered |
| A schedule is created with an invalid cron expression | The form blocks the save and the backend rejects the same expression with a descriptive error |

## Edge Cases
- Invalid cron expression blocked by frontend validation; backend also rejects with clear error
- Very frequent cron (`* * * * *` — every minute) handled without resource exhaustion
- Duplicate schedule name returns appropriate error to the user
- Schedule with no payload (null) accepted; persisted correctly
- Pause called on already-deleted schedule returns 404
- Engine recovers when zero active schedules exist (graceful no-op)
- DB connection loss during recovery — scheduler logs error, continues without crashing
- Permission revoked between schedule create and next execution — dispatch handles 403 gracefully
- Concurrent startup with multiple Control Center instances is mitigated by APScheduler's `replace_existing=True`

## Known Limitations
- All 7 E2E tests are mock-based; there is no real-backend E2E test that fires a scheduled job end-to-end
- SOP targeting was removed during implementation; only `agent` target type is supported
- No dedicated test for `SCHEDULER_CHECK_INTERVAL_SECONDS` env var behavior (covered by SchedulingEngine unit tests indirectly)

## Test File References

### Backend
- `backend/tests/test_scheduling.py` — 22 tests (21 pass, 1 skipped) covering:
  - `TestScheduleCRUD` — create 201, list, get by ID, 404, update, soft delete, duplicate name rejection
  - `TestSchedulePauseResume` — pause, resume, pause-deleted 404
  - `TestExecutionHistory` — empty list, with data, pagination, 404 for unknown schedule
  - `TestSchedulingEngine` — start/shutdown, add/remove job, remove nonexistent, pause/resume job, recover (with and without active schedules), invalid cron expression

### Frontend
- `frontend/src/__tests__/ScheduleManagerPage.test.tsx` — 8 tests: list rendering, cron display, status labels, i18n title, create button, dialog open, save flow, action buttons
- `frontend/src/__tests__/CronEditor.test.tsx` — 1 test: renders without crashing
- `frontend/src/__tests__/ExecutionHistory.test.tsx` — 3 tests: dialog visibility toggle, loading state, content rendering
- `frontend/src/__tests__/PayloadEditor.test.tsx` — 6 tests: initial key-value rendering, empty initial, add row, remove row, key/value field change callbacks

### E2E
- `e2e/tests/scheduling.spec.ts` — 7 tests covering the full lifecycle: list, create, pause, resume, delete, execution history, edit

## Change History

| Change | Description | Added |
|--------|-------------|-------|
| implement-schedule-feature | Initial scheduling feature: schedule CRUD, pause/resume lifecycle, execution history, SchedulingEngine with APScheduler, cron editor, payload editor, and E2E lifecycle coverage | 2026-06-09 |
