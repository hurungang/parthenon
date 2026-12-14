# Demo Cases: builtin-agent-identities
<!-- Curated representative scenarios for product demo -->
<!-- Use with: /demo-app --cases docs/changes/builtin-agent-identities/demo-cases.md -->

## Grep Patterns
<!-- One Playwright test title per line (must match the test's describe + test name exactly) -->
<!-- demo-app reads these lines and joins them into a --grep regex -->
- Built-in identities — create with no provider > create a built-in identity, see it in the list with kind + quota strip update
- Built-in identities — role assignment > assign a role via the shared dialog
- Built-in identities — agent-type binding credential refusal > saving a built-in identity bound to a per-identity server shows the refusal banner
- Built-in identities — retire > retiring keeps the row and shows Deprovisioned
- Built-in identities — delete lifecycle > delete is blocked while an agent type references it, then succeeds
- Built-in identities — quota 403 in dialog > a 403 at creation renders the structured QuotaBlockedAlert in the dialog

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
|---|---------|---------------|-----------|-----------|
| 1 | Provider-free creation with on-demand guidance | A tenant with no identity provider creates a built-in identity from a dialog with a single limitations bar and help dialog, and the new row appears with its Built-in kind, no token surface, and an updated quota strip — no reload | `e2e/tests/builtin-agent-identities.spec.ts` | create a built-in identity, see it in the list with kind + quota strip update |
| 2 | Role assignment parity | Assigning an agent role to a built-in identity through the same shared dialog provider-backed identities use | `e2e/tests/builtin-agent-identities.spec.ts` | assign a role via the shared dialog |
| 3 | Agent-type binding with save-time credential refusal | Binding a built-in identity to a role/SOP that reaches a per-identity-credential MCP server shows the structured refusal banner naming the server before anything is saved | `e2e/tests/builtin-agent-identities.spec.ts` | saving a built-in identity bound to a per-identity server shows the refusal banner |
| 4 | Retire lifecycle | Retiring explains the Active → Deprovisioned transition and keeps the row listed as Deprovisioned instead of deleting it | `e2e/tests/builtin-agent-identities.spec.ts` | retiring keeps the row and shows Deprovisioned |
| 5 | Delete blocked-while-referenced vs delete success | Delete on a referenced identity is refused with the referencing agent type and a re-point instruction; after re-pointing, delete removes the row | `e2e/tests/builtin-agent-identities.spec.ts` | delete is blocked while an agent type references it, then succeeds |
| 6 | Quota boundary feedback (structured 403) | Creating past the built-in identity limit renders the actionable tier/limit/usage alert with upgrade-or-connect-provider guidance inside the still-open dialog | `e2e/tests/builtin-agent-identities.spec.ts` | a 403 at creation renders the structured QuotaBlockedAlert in the dialog |
