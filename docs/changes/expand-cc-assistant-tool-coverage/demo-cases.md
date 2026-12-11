# Demo Cases: expand-cc-assistant-tool-coverage
<!-- Curated representative scenarios for product demo -->
<!-- Use with: /demo-app --cases docs/changes/expand-cc-assistant-tool-coverage/demo-cases.md -->

## Grep Patterns
<!-- One Playwright test title per line (must match the test's describe + test name exactly) -->
<!-- demo-app reads these lines and joins them into a --grep regex -->
<!-- Separator note: Playwright matches --grep against titlePath joined by a SINGLE SPACE, and
     parentheses must be escaped. Verified with `--list --grep` (the "describe > test" and
     "describe › test" forms both select 0 tests; the lines below select exactly these 5). -->
- Control Center Assistant — Integrations coverage journey \(mocked WS/API\) preview is presented, approval is sent, and the channel is visible afterwards
- Real Backend Integration - assistant tool coverage \(MCP\) notification channel create is idempotent and never leaks a secret value
- Real Backend Integration - assistant tool coverage \(MCP\) list_dashboard_metrics answers snapshot counts \(read-only observability\)
- Real Backend Integration - assistant tool coverage \(MCP\) API-key lifecycle: create mints no plaintext and revoke is idempotent
- Real Backend Integration - assistant tool coverage \(MCP\) destructive and platform-console requests are refused in-band

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
|---|---------|---------------|-----------|-----------|
| 1 | Confirm-before-write (chat surface) | Conversation history renders the assistant's canonical preview table ("Create Notification Channel: Ops Alerts" with name / channel_type / description); approving from the intervention inbox sends `approval_value: true`; the created channel "Ops Alerts" (Slack) is then visible in Notification Configuration. | e2e/tests/control-center-assistant-tool-coverage.spec.ts | preview is presented, approval is sent, and the channel is visible afterwards |
| 2 | New write family end-to-end (notification channel) | Assistant creates a Slack notification channel through the real MCP server; list-before-create keeps the demo re-runnable; read-back returns name, type and active state; the payload exposes configuration indicators only — no property value. | e2e/tests/control-center-assistant-tool-coverage.spec.ts | notification channel create is idempotent and never leaks a secret value |
| 3 | Read-only operational insight (dashboard) | Assistant answers from live dashboard metrics: snapshot counts (agent types, identities, roles, pending interventions, …) returned as numeric facts — observation only, nothing altered. | e2e/tests/control-center-assistant-tool-coverage.spec.ts | list_dashboard_metrics answers snapshot counts (read-only observability) |
| 4 | Credential minting + revoke (API key) | Create an agent API key: one-time delivery notice, `phn_sk_` prefix only, never the plaintext key; revoke reports `revoked`, a second revoke reports `already_applied: true` — applied exactly once and never deleted. | e2e/tests/control-center-assistant-tool-coverage.spec.ts | API-key lifecycle: create mints no plaintext and revoke is idempotent |
| 5 | In-scope refusal semantics | A delete-shaped call is declined with `deletion_not_supported`; a platform-console call is declined with `out_of_scope` — both in-band, with no write and no JSON-RPC error. | e2e/tests/control-center-assistant-tool-coverage.spec.ts | destructive and platform-console requests are refused in-band |

_Cases 2–5 exercise the live stack (Control Center :8000 + Communication Hub :8002) with the `admin@parthenon.local` dev account; case 1 mocks the WS/REST transport and runs standalone against the dev server (:5173)._
