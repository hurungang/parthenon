import asyncio, os, sys
os.environ["DATABASE_URL"] = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"
os.environ["ENVIRONMENT"] = "test"
sys.path.insert(0, "backend")

from app.db.session import AsyncSessionLocal
from app.services.tenancy.platform_settings_service import get_platform_settings_service
from app.services.tenancy.root_tenant import get_root_tenant_context


async def main():
    async with AsyncSessionLocal() as db:
        svc = get_platform_settings_service()
        print("mt enabled:", await svc.is_multi_tenancy_enabled(db))
        ctx = await get_root_tenant_context(db)
        print("root ctx:", ctx)

asyncio.run(main())
