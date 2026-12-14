# Demo Cases: platform-user-password-reset
<!-- Curated representative scenarios for product demo -->
<!-- Use with: /demo-app --cases docs/changes/platform-user-password-reset/demo-cases.md -->

## Grep Patterns
<!-- One Playwright test title per line (must match the test's describe + test name exactly) -->
<!-- demo-app reads these lines and joins them into a --grep regex -->
- Password reset (mocked) > full journey: request → confirmation → weak blocked → reset → signed out
- Password reset (mocked) > expired link shows the reason panel with a new-link action
- Password reset (mocked) > used link shows the used panel (single-use)
- Password reset (mocked) > unverified account: reset succeeds but sign-in stays blocked with a verification route
- Password change (mocked) > shows the account-wide notice and keeps this device signed in on success
- Password change (mocked) > a wrong current password is inline and does not sign the user out
- Password change (mocked) > a federated session is routed to its identity provider

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
|---|---------|---------------|-----------|-----------|
| 1 | Forgot-password request + reset success | A user requests a reset from the public page, gets the neutral "Check your email" confirmation, opens the emailed link, is blocked from a weak password, sets a compliant one, and is signed out with no session stored before continuing to sign in | `e2e/tests/password-reset.spec.ts` | full journey: request → confirmation → weak blocked → reset → signed out |
| 2 | Expired reset link | Opening an expired link and submitting shows the expired panel with a "request a new link" action instead of a reset | `e2e/tests/password-reset.spec.ts` | expired link shows the reason panel with a new-link action |
| 3 | Single-use reset link | Redeeming an already-used link renders the "used" panel, proving the link cannot be replayed | `e2e/tests/password-reset.spec.ts` | used link shows the used panel (single-use) |
| 4 | Reset never verifies an address | A reset on an unverified account succeeds but keeps sign-in blocked; the success surface and the sign-in refusal both offer verification resend, and no token is stored | `e2e/tests/password-reset.spec.ts` | unverified account: reset succeeds but sign-in stays blocked with a verification route |
| 5 | Signed-in password change stays signed in | Changing a password from Security settings shows the account-wide notice, succeeds, keeps this device signed in with the re-minted token, and reports the mail outcome honestly | `e2e/tests/password-change.spec.ts` | shows the account-wide notice and keeps this device signed in on success |
| 6 | Wrong current password (no sign-out) | An incorrect current password is shown inline on the form and the user is not logged out or navigated away | `e2e/tests/password-change.spec.ts` | a wrong current password is inline and does not sign the user out |
| 7 | Federated user routed to provider | A federated session sees the identity-provider notice instead of a password form, so no dead self-service flow is offered | `e2e/tests/password-change.spec.ts` | a federated session is routed to its identity provider |
