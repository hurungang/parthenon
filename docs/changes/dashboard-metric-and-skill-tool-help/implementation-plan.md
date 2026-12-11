# Implementation Plan: dashboard-metric-and-skill-tool-help

## Overview

Exclude platform-owned MCP entities from the dashboard server count and replace inline tool descriptions with a per-tool help icon in the skill editor. Both are presentation-level corrections with focused tests.

## Task Checklist

### Phase 1 — Dashboard MCP metric

- [x] 1.1 — Exclude system-managed MCP slugs from the dashboard count
- [x] 1.2 — Add the count-filter regression test

### Phase 2 — Skill tool help

- [x] 2.1 — Render tool names only in the picker
- [x] 2.2 — Add a per-tool help popover that does not toggle selection
- [x] 2.3 — Add component tests for hidden/available descriptions

### Phase 3 — Verification

- [x] 3.1 — Run backend dashboard tests
- [x] 3.2 — Run the affected frontend suites and type-check

## Phase 1 — Dashboard MCP metric

### 1.1 — Exclude system-managed MCP slugs from the dashboard count
Filter `McpServer.slug` against `SYSTEM_MANAGED_SERVER_SLUGS` in the snapshot count.
**Done when:** built-ins never increment the metric.

### 1.2 — Add the count-filter regression test
Seed a user server plus `system`/`decision`/`cc` and assert the count is 1.
**Done when:** the test fails without the filter and passes with it.

## Phase 2 — Skill tool help

### 2.1 — Render tool names only
Remove the inline description from each tool row.
**Done when:** the picker shows names only.

### 2.2 — Add a per-tool help popover
Add a `?` icon beside each described tool; stop propagation so selection is unchanged.
**Done when:** the description opens in a popover and the checkbox does not toggle.

### 2.3 — Add component tests
Assert hidden-by-default, shown-on-help, and selection unchanged.
**Done when:** the tests pass.

## Phase 3 — Verification

### 3.1 — Backend dashboard tests
Run the metrics and dashboard API suites.
**Done when:** green.

### 3.2 — Frontend suites and type-check
Run the skill editor suites and `tsc --noEmit`.
**Done when:** green.

## Completion Checklist

- [x] Dashboard counts only user-managed MCP servers
- [x] Tool picker shows names by default
- [x] Each described tool has a working help icon
- [x] Help click does not toggle selection
- [x] Tests pass
