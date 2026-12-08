# E2E Tests

End-to-end tests for the Parthenon platform using Playwright.

External contributions to this test suite are covered by the repository CLA
process. See [../CLA.md](../CLA.md) and [../CONTRIBUTING.md](../CONTRIBUTING.md).

## Real-backend specs and test data

Specs named `*.real-backend.spec.ts` hit a live backend. Several of them create
workspaces with `e2e-*`, `probe-*` or `dbg-*` slugs through self-serve
registration, and those workspaces are **not** deleted by the run. Each tenant
also receives a seeded `control-center-assistant` agent type.

With multi-tenancy **off** the database is intentionally unscoped (the
one-tenant world), so leftover test workspaces become visible in the root
workspace as an apparent crowd of `control-center-assistant` rows and test
identities. Clean them up after a real-backend run:

```bash
# from the repo root — dry run first
python scripts/cleanup-test-data.py

# delete e2e-/probe-/dbg- workspaces (only test-prefixed slugs)
python scripts/cleanup-test-data.py --apply
```

The script cascades tenant data through `TenantService.delete`; it never touches
the root workspace, and it only removes identities that no agent type
references.
