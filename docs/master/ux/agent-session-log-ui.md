<!--
Agent Session Log UI Specification
This document describes the business requirements for the user-friendly agent session log UI in the Parthenon platform. No implementation or code details are included.
-->

# Agent Session Log UI

## Overview

The agent session log UI presents agent execution logs in a clear, accessible format for all user types. The interface highlights key information (identity, role, SOP/skills, plan, model, and results) and organizes execution steps into collapsible sections. A toggle allows users to switch between user-friendly summaries and raw technical logs.

## Business Requirements
- Display high-level agent session information: identity, role, SOP/skills, plan, model, and result summary
- Group all LLM/model iterations into a collapsible section labeled "Agent Working Steps" (collapsed by default)
- Show each major task/step as a simple log message with details folded by default; clicking expands to show full details (e.g., implementation plan, tool calls)
- Provide a "Raw Log Toggle" to switch between user-friendly and raw technical logs
- Ensure the UI is accessible and usable for non-technical users (clear language, no jargon)
- Validate usability and comprehension through user testing with business and compliance personas

## Conversation Activity (as shipped)

- A conversational turn always shows one activity indicator while it is live — `thinking`,
  `using a tool`, `delegating`, `waiting for a delegated response`, `waiting for your input` — and
  the same indicator becomes the terminal label (`finished`, `failed`, `timed out`) when the turn
  ends. It is never left spinning, and a reload or reconnect restores the persisted state.
- When a turn pauses for human input the indicator switches to `Waiting for your input` in place;
  there is no blank window between the agent's message and the intervention request.
- A paused turn that can no longer be resumed shows one reason-specific terminal card
  (`expired`, pause point lost, stopped unexpectedly) with what happened, what was not written, a
  next step and **Reevaluate again** / **Dismiss** — never a generic timeout message.

## Out of Scope
- Backend log capture or storage changes
- Export formats (CSV, PDF, etc.)
- Changes to agent execution logic

## Result Envelope and Declared Result Type (as shipped)

- The result tab renders from the **Agent Result Envelope**, never from an inferred shape: status,
  **declared result type**, payload, validation status and contract metadata.
- The declared type is always visible: **Typed** (with the data-type name) or **Text**. Legacy
  stored `auto` / `markdown` / `json` read as **Text** (text renders as Markdown); a legacy `auto`
  row carries a **Legacy auto** marker and is never rewritten.
- Typed payloads render structurally; a **validation error** still completes the run, shows the
  recorded verdict and the **raw result as fallback**; a **failed** run shows the error with **no
  payload**; historical results render with the type resolved at read time.
- The same status, declared type and payload format appear in the execution log, result repository,
  agent outputs, delegation hand-off and third-party delivery.

## Delegation Depth and Log Scoping (as shipped)

- The guardrail summary shows **Delegation depth current / limit**, where the limit is the agent
  type's **configured** maximum — never a fixed platform value. The same maximum is shown on the
  configuration screen, so configuration and observed behaviour cannot disagree.
- An agent's log shows its **own execution** plus the **lifecycle of its direct delegations** only.
  The delegation card's peek is direct-child scoped and excludes the child's own delegation events;
  deeper activity is reached one hop at a time through **View Execution Logs**.
- A delegation that would exceed the configured maximum is recorded as
  `delegation_depth_blocked`, naming the target, current depth, next depth and configured maximum.
  It is **policy enforcement, not a functional failure**, and no child log exists because the
  delegation never started.

## Constraints
- Must preserve access to full raw logs for technical users
- No changes to backend log structure or API responses
- Must comply with audit and traceability requirements
