import asyncio, json, uuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DSN = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon"
TOOL_ID = "e09ed82b-8a8a-43f4-aa6e-d217d3410067"
AGENT_ID = "515c29fc-39e9-46e0-a8be-a6cb3f03ba33"

async def main():
    engine = create_async_engine(DSN)
    async with engine.connect() as conn:
        d = await conn.scalar(text("SELECT description FROM decision_tools WHERE id=:id"), {"id": TOOL_ID})
        print("=== FULL STORED DESCRIPTION ===")
        print(d)

        print("\n=== PLAN STEPS (airline-best-flight-booking-agent) ===")
        ps = await conn.scalar(text("SELECT plan_steps FROM agent_plans WHERE agent_type_id=:id"), {"id": AGENT_ID})
        print(json.dumps(ps, indent=2)[:3000])

        print("\n=== OPTIMIZED PLAN (ready) ===")
        row = (await conn.execute(text("""
            SELECT id, status, plan, error, generated_at, updated_at
            FROM optimized_implementation_plans
            WHERE agent_type_id=:id AND status='ready'
        """), {"id": AGENT_ID})).mappings().first()
        if row:
            print("id:", row["id"], "generated_at:", row["generated_at"])
            plan = row["plan"]
            print(json.dumps(plan, indent=2)[:2500])

        print("\n=== SKILL book-best-flight-for-group ===")
        sk = (await conn.execute(text("""
            SELECT id, name, instructions FROM skills WHERE id='cae5c5c8-b421-4bf7-957c-27d52a85f6b3'
        """))).mappings().first()
        print(json.dumps(dict(sk), indent=2, default=str)[:2000])

    await engine.dispose()

asyncio.run(main())
