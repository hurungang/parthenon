# Agent Outputs

## Overview
Agent Outputs introduces schema-validated, typed agent results as first-class platform artifacts. Every agent result is delivered inside one universal result shape (the Agent Result Envelope) carrying execution status, a declared result type, a payload, and contract metadata; a typed payload is validated against the [Agent Data Type Registry](./agent-data-types.md) entry assigned as the agent type's output contract and stored with a reference to it. This enables operators to browse, filter, and export typed agent outputs from a dedicated admin page, allows agents to programmatically query past typed outputs using the `query_result` system tool, and renders results in execution logs as structured field-by-field views instead of raw text. A result has one content type everywhere it appears — execution log, result repository, delegation hand-off, and third-party delivery — so the same result is never described as text in one surface and JSON in another. Text results (and conversational turns) continue to work as before.

## Business Goals
- Give operators a dedicated, filterable view of all agent outputs across the platform — by data type, date range, and agent type — eliminating the need to open individual execution logs.
- Enable CSV export of filtered outputs so operators can share results with external stakeholders or import them into reporting tools.
- Unlock result-analysis agent workflows by providing a `query_result` system tool that lets agents retrieve and reason across past typed outputs.
- Improve operator comprehension of agent results by rendering typed outputs in a schema-aware, field-by-field layout in execution logs.
- Ensure every saved typed output carries a reference to its data type schema, making downstream audit, automation, and governance straightforward.
- Remove ambiguity about a result's form: one content type and one validation verdict per result, consistent across every surface that displays it.

## Who Uses It
- **Operators / Business Users**: Browse and filter agent outputs from the Agent Outputs admin page; view structured results in execution logs; export filtered results as CSV.
- **SOP Authors / Agent Designers**: Design agent workflows that leverage `query_result` to build cross-session analysis and reporting agents.
- **Compliance & Audit Staff**: Search and retrieve typed outputs by data type and time range for audit evidence; verify schema compliance per result.
- **Platform Administrators**: Govern input and output contract assignments and ensure the data type registry powers consistent result structures.

## What It Does

### Typed Output Persistence
- When a non-conversational agent with a typed result type and an assigned output data type completes execution, the platform validates the result against the data type schema.
- On validation success, the typed result is saved with a reference to the data type, making it queryable by schema; the recorded validation verdict is `valid`.
- On validation failure, the execution still completes, but a validation error is recorded (`validation_error`) and surfaced in the execution log alongside a raw-output fallback.
- Text results (and conversational turns, which are always text) carry a "not applicable" validation verdict and are stored and delivered as text.

### Agent Outputs Admin Page
- A dedicated "Agent Outputs" page is available under the Agents group in the admin sidebar navigation.
- Typed results and text results are shown separately, so operators can focus on the results they care about.
- The page provides a filter bar with:
  - **Data type selector** (typed results): Filters results to a specific data type from the registry.
  - **Agent type selector**: Filters results produced by a specific agent type.
  - **Date range picker**: Scopes results to a custom time window.
- When a data type is selected, the results table adapts its columns to display that data type's fields as flattened columns, so operators see field values directly in the table.
- Each row shows the timestamp, agent type, data type (where applicable), declared result type, flattened field values, and a validation status indicator (valid or validation error).
- Clicking a row opens a detail panel showing the complete output rendered field-by-field according to the data type schema, with each field's name and value shown.
- Results refresh automatically when filter criteria change.
- Pagination is supported for large result sets.
- A CSV export button downloads the currently filtered results for external use, carrying the same result type and validation status shown on screen.

### Execution Log Result Rendering
- In the execution log dialog, the Result tab renders every result from its result envelope and declared result type.
- For typed results, the tab renders a structured field-by-field view: each field displays its name and its value formatted by type (booleans as toggle indicators, dates as formatted dates, enums as chips, numbers and strings as-is, child records and lists expanded structurally).
- The Result tab label shows the declared result type, and for typed results also the data type name (for example, "Result [IncidentReport]").
- If schema validation failed, a prominent validation message recording the verdict appears in the Result tab, and the raw (unvalidated) output is shown as fallback.
- For text results, the platform performs content-type detection at render time: if HTML tags are detected, the content renders directly as rich HTML (bypassing markdown conversion); if no HTML tags are detected, the content continues through standard markdown rendering. This ensures HTML-rich agent responses display correctly instead of appearing as corrupted markdown or raw markup.
- All rendered result areas include a maximize button that lets operators expand the output into a focused, full-content view for reviewing large or complex agent results without surrounding UI distractions.
- Results recorded before the unified result contract remain readable, with their result type resolved for them.

### query_result System Tool
- A new `system____query_result` tool is available to all agents by default.
- Agents call the tool with a data type name and optional filters (date range, specific field values).
- The tool returns a list of matching typed results conforming to the requested data type schema.
- This enables result-analysis agent types: an agent can query past outputs, compare them, identify trends, or generate summary reports — all within a single SOP.
- The tool follows the explicit-trigger pattern: it must be referenced in agent instructions or SOP steps to be used; it does not fire automatically.
- If an agent calls `query_result` with an invalid or non-existent data type name, a descriptive error is returned.

## User Stories
- As an **Operator**, I want to browse all typed agent outputs from a single admin page, filtering by data type, date range, and agent type, so that I can find and review results without opening individual execution logs.
- As an **Operator**, I want to export filtered results as CSV, so that I can share output data with colleagues or load it into reporting tools.
- As an **Operator**, I want the execution log Result tab to display typed agent output as a structured field-by-field view, so that I can read results quickly without interpreting raw JSON.
- As an **Operator**, I want to see a validation error warning in the execution log when an agent's output did not match its assigned schema, so that I know the result may need manual review.
- As an **SOP Author**, I want to instruct agents to call `query_result` to retrieve past typed outputs, so that I can build analysis agents that reason across multiple prior results.
- As a **Compliance Auditor**, I want to see the data type name for each saved agent result, so that I can verify output format compliance.
- As a **Platform Administrator**, I want typed output results to carry their data type schema reference, so that every saved result is traceable to its governing schema.

## Acceptance Criteria
- When a non-conversational agent with a typed result type and an assigned output data type completes execution, its result is validated against the data type schema.
- On validation success, the typed result is saved with the data type reference and is immediately queryable from the Agent Outputs page.
- On validation failure, the execution completes with a validation error recorded; the verdict is visible in the execution log and the raw output is available as fallback.
- Text results and conversational turns carry a "not applicable" validation verdict and render as text.
- The Agent Outputs page is accessible from the admin sidebar under the Agents group.
- Filtering by data type, date range, and agent type works correctly and refreshes the results table without manual page reload; typed results and text results can be viewed separately.
- When a data type filter is applied, the results table columns adapt to display that data type's fields.
- Every listed result shows its declared result type and validation status, including when a result is text.
- Clicking a result row opens a detail view with full field-by-field rendering per the data type schema, including each field's name.
- CSV export downloads filtered results with correct column headers, data, result type, and validation status.
- Pagination handles large result sets without performance degradation.
- The execution log Result tab renders every result from its envelope and declared result type, with typed results shown as a structured field view with per-field type-appropriate formatting.
- The Result tab label shows the declared result type and, for typed results, the data type name.
- Schema validation failures are displayed prominently in the Result tab with a raw output fallback.
- The same result shows the same content type and validation status in the execution log, the Agent Outputs page, delegation hand-offs, and third-party delivery.
- Results recorded before the unified result contract remain readable and are not retroactively revalidated.
- The `query_result` tool is available to all agents and returns typed results filtered by data type name and optional criteria.
- `query_result` returns a descriptive error when called with an invalid data type name.
- Text agent types and conversational agents continue to function without regression.

### Third-Party Delivery
- When an agent type is invoked through a third-party [client](third-party-agent-integration.md), the delivered result uses the same result shape the product shows — execution status, declared result type, payload, and validation status, with a raw-output fallback where applicable.
- Invalid or schema-inconsistent submissions from third parties are rejected with a clear description of the expected input shape.

## Out of Scope
- Typed outputs for conversational agents — only non-conversational agents are in scope.
- Real-time streaming of typed results — results are available after execution completes.
- Data type versioning or automatic schema migration — existing results retain their original schema snapshot.
- Export integrations to external systems (data warehouse, cloud storage) — CSV export from the UI is the only export mechanism.
- Automatic re-validation of past results when a data type schema is edited — past results are not retroactively validated.
- Changes to conversation history storage or how conversational interactions are persisted.

## Dependencies & Constraints
- Depends on the [Agent Data Type Registry](./agent-data-types.md) as the source of truth for output contracts.
- Depends on the existing result repository to store typed outputs with schema references; backwards compatibility with older results must be maintained.
- The execution log viewer (agent-session-logs feature) must render results from the envelope and declared result type.
- Agent Runtime must access the data type registry (via Control Center) to perform schema validation at execution completion.
- The `query_result` tool must respect the agent's access scope; an agent can only query results it is authorized to see.
- Must comply with service segregation rules: Control Center owns the data type registry; Agent Runtime performs read-only validation.
- The Agent Outputs admin page must follow the existing admin UI patterns (filter bar, paginated table, detail dialog).

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), agent outputs are tenant-owned: only the owning tenant's members and agents can view, search, or export them, and the `query_result` system tool resolves the data type and queries outputs strictly within the calling tenant — a data type name that exists in two tenants yields only the calling tenant's results. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
