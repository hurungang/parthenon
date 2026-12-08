#!/usr/bin/env python3
"""Remove end-to-end test tenants and leftover test artifacts from a dev DB.

The Playwright real-backend specs create tenants with `e2e-*`, `probe-*` and
`dbg-*` slugs and (historically) never removed them. Each tenant also gets a
seeded `control-center-assistant` agent type, so a few test runs make the Agent
Types list look full of duplicates when multi-tenancy is off (scoping is
intentionally disabled in the one-tenant world).

Usage (from the repo root):

    python scripts/cleanup-test-data.py                 # dry run (default)
    python scripts/cleanup-test-data.py --apply         # delete test tenants
    python scripts/cleanup-test-data.py --apply --root-artifacts

`--root-artifacts` additionally removes leftover agent types named `e2e-*` /
`test-agent` in the remaining tenants, and unreferenced identities named
`test_agent...`. Referenced identities are reported and left alone.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import func, select  # noqa: E402

from app.db.models.agents import (  # noqa: E402
    AgentIdentity,
    AgentType,
)
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.session import AsyncSessionLocal  # noqa: E402
from app.services.tenancy.tenant_service import TenantService  # noqa: E402

TEST_PREFIXES = ("e2e-", "probe-", "dbg-")
TEST_IDENTITY_NAMES = (
    "test_agent@ai_agents",
    "test_agent_2@ai_agents",
    "test-buildin-agent-identity",
)


async def _run(apply: bool, root_artifacts: bool) -> int:
    from sqlalchemy import or_

    async with AsyncSessionLocal() as db:
        stmt = select(Tenant)
        conditions = [Tenant.slug.like(f"{prefix}%") for prefix in TEST_PREFIXES]
        tenants = list(
            (await db.execute(stmt.where(or_(*conditions)))).scalars().all()
        )
        print(f"Test tenants matching {', '.join(TEST_PREFIXES)}: {len(tenants)}")
        for tenant in tenants:
            print(f"  - {tenant.slug}  ({tenant.name})")

        if apply and tenants:
            service = TenantService()
            for tenant in tenants:
                await service.delete(
                    db, tenant.id, confirm_slug=tenant.slug, actor_id=None
                )
                await db.commit()
                print(f"  deleted {tenant.slug}")

        if root_artifacts:
            stmt = select(AgentType)
            from sqlalchemy import or_

            types = list(
                (
                    await db.execute(
                        stmt.where(
                            or_(
                                AgentType.name.like("e2e-%"),
                                AgentType.name == "test-agent",
                            )
                        )
                    )
                ).scalars().all()
            )
            print(f"\nLeftover test agent types: {len(types)}")
            for agent_type in types:
                print(f"  - {agent_type.name}")
                if apply:
                    await db.delete(agent_type)
            if apply and types:
                await db.commit()

            identities = list(
                (
                    await db.execute(
                        select(AgentIdentity).where(
                            AgentIdentity.name.in_(TEST_IDENTITY_NAMES)
                        )
                    )
                ).scalars().all()
            )
            print(f"\nTest identities: {len(identities)}")
            for identity in identities:
                refs = (
                    await db.execute(
                        select(func.count())
                        .select_from(AgentType)
                        .where(AgentType.identity_id == identity.id)
                    )
                ).scalar_one()
                note = f"{refs} agent type reference(s)"
                if refs:
                    print(f"  - {identity.name}: KEPT ({note})")
                    continue
                print(f"  - {identity.name}: {'deleted' if apply else 'would delete'}")
                if apply:
                    await db.delete(identity)
            if apply:
                await db.commit()

        if not apply:
            print("\nDry run only. Re-run with --apply to delete.")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually delete (default is a dry run).",
    )
    parser.add_argument(
        "--root-artifacts",
        action="store_true",
        help="Also remove leftover test agent types / unreferenced identities.",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args.apply, args.root_artifacts))


if __name__ == "__main__":
    raise SystemExit(main())
