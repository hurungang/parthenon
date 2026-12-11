import asyncio, os, uuid, sys
os.environ["DATABASE_URL"] = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"
os.environ["ENVIRONMENT"] = "test"
sys.path.insert(0, "backend")

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.db.models.mcp_hub import McpServer, McpSession, McpSessionAuthType
from app.db.models.tenant import Tenant
from app.db.session import Base
from app.db.tenant_scoping import apply_tenant_scope, register_tenant_scope_listener

TA = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
TB = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

async def main():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    register_tenant_scope_listener()
    SL = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with SL() as db:
        db.add_all([Tenant(id=TA, name="A", slug="a"), Tenant(id=TB, name="B", slug="b")])
        await db.flush()
        sa = McpServer(id=uuid.uuid4(), tenant_id=TA, name="A", slug="a-s", base_url="http://a")
        sb = McpServer(id=uuid.uuid4(), tenant_id=TB, name="B", slug="b-s", base_url="http://b")
        db.add_all([sa, sb]); await db.flush()
        db.add_all([
            McpSession(id=uuid.uuid4(), server_id=sa.id, name="a-sess", auth_type=McpSessionAuthType.oauth2, is_active=True, requires_reauth=True),
            McpSession(id=uuid.uuid4(), server_id=sb.id, name="b-sess", auth_type=McpSessionAuthType.oauth2, is_active=True, requires_reauth=True),
        ])
        await db.commit()

    async with SL() as db:
        apply_tenant_scope(db, TB)
        stmt = select(McpSession).join(McpServer, McpServer.id == McpSession.server_id).where(McpSession.is_active == True)
        rows = (await db.execute(stmt)).scalars().all()
        print("tenant B rows:", [r.name for r in rows])
        # compiled
        from sqlalchemy.dialects import postgresql
        print("SQL:", str(stmt.compile(dialect=postgresql.dialect())))

asyncio.run(main())
