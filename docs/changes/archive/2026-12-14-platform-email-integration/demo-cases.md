# Demo Cases: platform-email-integration
<!-- Curated representative scenarios for product demo -->
<!-- Use with: /demo-app --cases docs/changes/platform-email-integration/demo-cases.md -->

## Grep Patterns
<!-- One Playwright test title per line (must match the test's describe + test name exactly) -->
<!-- demo-app reads these lines and joins them into a --grep regex -->
- Platform email — operator > configures SMTP, shows configured + derived availability, never echoes the credential
- Platform email — operator > test send success moves availability to Working
- Platform email — operator > test send failure shows the provider reason and no success copy
- Platform email — operator > renders a derived failing state with the reason and closes registration
- Platform email — visitor > registration is unavailable with one message and no form when the gate is closed
- Platform email — visitor > registration navigates to check-email with no token in storage
- Platform email — visitor > blocked sign-in shows the refusal and resends; a wrong password stays generic
- Platform email — visitor > a valid link verifies, then the same credentials sign in
- Platform email — verification link states > expired, already-used and superseded links each refuse and route to a new link
- Platform email — tenant boundary > a tenant admin deep-linking to platform settings is refused and never reaches the integration

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
|---|---------|---------------|-----------|-----------|
| 1 | Integration configuration + derived availability | The operator saves an SMTP relay (sender, host, port, username, password), sees the card switch to Configured with "Configured — not yet verified" and the "Configured is not the same as working" note — and the credential never appears on the page | `e2e/tests/platform-email.spec.ts` | configures SMTP, shows configured + derived availability, never echoes the credential |
| 2 | Test send success | Sending a test message to a chosen address reports "Test message delivered" and moves availability to Working | `e2e/tests/platform-email.spec.ts` | test send success moves availability to Working |
| 3 | Test send failure (honest reporting) | A provider rejection shows "Test message failed" with the provider reason and never shows success copy | `e2e/tests/platform-email.spec.ts` | test send failure shows the provider reason and no success copy |
| 4 | Failing state closes registration | A derivably failing integration renders "Platform email is failing" with the reason and states that self-serve registration is closed while delivery is not working | `e2e/tests/platform-email.spec.ts` | renders a derived failing state with the reason and closes registration |
| 5 | Registration availability gate | With email unavailable, a visitor sees one deployment-level "Registration is unavailable" message and no form or submit path at all | `e2e/tests/platform-email.spec.ts` | registration is unavailable with one message and no form when the gate is closed |
| 6 | Registration → check-email (no session) | A visitor registers, lands on "Check your email" with their address and the honest send outcome, and no access token is stored in local or session storage | `e2e/tests/platform-email.spec.ts` | registration navigates to check-email with no token in storage |
| 7 | Blocked sign-in + resend | The correct password for an unverified account is refused with "Email not verified — sign-in is locked" plus a resend action that reports "delivery not confirmed"; a wrong password stays generic | `e2e/tests/platform-email.spec.ts` | blocked sign-in shows the refusal and resends; a wrong password stays generic |
| 8 | Verification link success | Opening a valid link shows "Your email address is verified" without signing in, and the same credentials then sign in successfully to the dashboard | `e2e/tests/platform-email.spec.ts` | a valid link verifies, then the same credentials sign in |
| 9 | Verification link terminal states | Expired, already-used (consumed) and superseded links each render their own refusal panel, offer a request-new-link route, withhold sign-in, and store no session | `e2e/tests/platform-email.spec.ts` | expired, already-used and superseded links each refuse and route to a new link |
| 10 | Tenant boundary | A customer-tenant admin who deep-links to the platform console is refused with "Platform access denied"; the platform email card is never rendered and its read/write endpoints are never called | `e2e/tests/platform-email.spec.ts` | a tenant admin deep-linking to platform settings is refused and never reaches the integration |
