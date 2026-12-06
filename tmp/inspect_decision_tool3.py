import asyncio, json
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DSN = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon"
AGENT_ID = "515c29fc-39e9-46e0-a8be-a6cb3f03ba33"

async def main():
    engine = create_async_engine(DSN)
    async with engine.connect() as conn:
        row = (await conn.execute(text("""
            SELECT id, status, plan_steps, fully_scripted, created_at, updated_at
            FROM optimized_implementation_plans
            WHERE agent_type_id=:id AND status='ready'
        """), {"id": AGENT_ID})).mappings().first()
        if row:
            print("optimized plan id:", row["id"], "fully_scripted:", row["fully_scripted"], "updated:", row["updated_at"])
            print(json.dumps(row["plan_steps"], indent=2)[:4000])

        print("\n=== SKILL ===")
        sk = (await conn.execute(text("""
            SELECT id, name, instructions FROM skills WHERE id='cae5c5c8-b421-4bf7-957c-27d52a85f6b3'
        """))).mappings().first()
        print(json.dumps(dict(sk), indent=2, default=str)[:2500])

        print("\n=== SCRIPT DEFINITIONS for skill/agent ===")
        rows = (await conn.execute(text("""
            SELECT id, name, skill_id, source_optimized_plan_id FROM script_definitions
            WHERE skill_id='cae5c5c8-b421-4bf7-957c-27d52a85f6b3'
        """))).mappings().all()
        for r in rows:
            print(dict(r))
        print("\n=== SCRIPT VERSIONS ===")
        v = (await conn.execute(text("""
            SELECT id, definition_id, version, lifecycle_status, updated_at FROM script_versions
            ORDER BY updated_at DESC LIMIT 10
        """))).mappings().all()
        for r in v:
            print(dict(r))
    await engine.dispose()

asyncio.run(main())
