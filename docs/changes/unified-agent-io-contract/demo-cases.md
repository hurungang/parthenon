# Demo Cases: unified-agent-io-contract
<!-- Curated representative scenarios for product demo -->
<!-- Use with: /demo-app --cases <docs-folder>/changes/unified-agent-io-contract/demo-cases.md -->

> **Status note (2026-11-23):** these E2E journeys are authored and compile, but the
> local machine was too degraded to execute Playwright during `/es-change-apply`
> (page loads never completed; the pre-existing `data-types-crud.spec.ts` fails at the
> same `page.goto` step). Re-run the demo once the dev server / machine is stable.

## Grep Patterns
<!-- One Playwright test title per line (must match the test's describe + test name exactly) -->
<!-- demo-app reads these lines and joins them into a --grep regex -->
- Unified IO — data type editor > create a data type with a list-of-child field
- Unified IO — agent contract form > typed input and typed result enforce their data-type contracts
- Unified IO — agent contract form > conversational agents fix the result type to markdown with no selector
- Unified IO — structured launch > repeatable child rows block an invalid launch and submit a valid one
- Unified IO — envelope result rendering > markdown delegated result shows the badge and the semantic-step hint
- Unified IO — envelope result rendering > a failed run renders the failure reason without a result payload

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
|---|---------|---------------|-----------|-----------|
| 1 | Data type registry — child types + lists | Create `TripBooking` with a `passengers` field that is a **list of the child `passenger` data type**, with the resolved schema preview showing "list of passenger" | `e2e/tests/unified-io-contract.spec.ts` | create a data type with a list-of-child field |
| 2 | Agent I/O contract form | Typed input + Typed result each **require a data type**; inline errors guide the fix; the boundary chip flips to "Scriptable boundary" | `e2e/tests/unified-io-contract.spec.ts` | typed input and typed result enforce their data-type contracts |
| 3 | Conversational contract exception | A conversational agent shows **"Markdown — automatic"** with no result-type or data-type selector — the contract cannot be misconfigured | `e2e/tests/unified-io-contract.spec.ts` | conversational agents fix the result type to markdown with no selector |
| 4 | Structured typed input | Passenger **repeatable rows** (add/remove) derived from the input contract; an invalid launch is blocked with field-level errors and starts no run; a valid launch posts N records, not a delimited string | `e2e/tests/unified-io-contract.spec.ts` | repeatable child rows block an invalid launch and submit a valid one |
| 5 | Envelope result rendering | A delegated markdown result shows the **declared result type badge** and "Semantic step — not scriptable"; the payload renders as markdown | `e2e/tests/unified-io-contract.spec.ts` | markdown delegated result shows the badge and the semantic-step hint |
| 6 | Failure envelope | A failed run renders the **failure reason** with no fabricated result payload | `e2e/tests/unified-io-contract.spec.ts` | a failed run renders the failure reason without a result payload |
