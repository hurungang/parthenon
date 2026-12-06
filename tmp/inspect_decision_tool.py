import asyncio, json, uuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DSN = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon"

async def main():
    engine = create_async_engine(DSN)
    async with engine.connect() as conn:
        tool = (await conn.execute(text("""
            SELECT id, tenant_id, name, purpose, description, input_data_type_id,
                   output_data_type_id, state_preset, status, enabled, updated_at
            FROM decision_tools
            WHERE name = 'best-flight-strategy-picker'
        """))).mappings().first()
        print("=== DECISION TOOL ===")
        if not tool:
            print("NOT FOUND")
        else:
            for k, v in tool.items():
                if k == "description" and v:
                    print(f"{k}: {v[:600]}")
                else:
                    print(f"{k}: {v}")

            qs = (await conn.execute(text("""
                SELECT question_key, question_type, instructions, criteria_options, ordering, is_required
                FROM decision_tool_questions WHERE decision_tool_id = :tid ORDER BY ordering
            """), {"tid": tool["id"]})).mappings().all()
            print(f"\n=== MANUAL QUESTIONS ({len(qs)}) ===")
            for q in qs:
                print(dict(q))

            if tool["output_data_type_id"]:
                dt = (await conn.execute(text("""
                    SELECT id, name, slug, fields, schema, updated_at FROM agent_data_types WHERE id = :id
                """), {"id": tool["output_data_type_id"]})).mappings().first()
                print("\n=== OUTPUT DATA TYPE ===")
                print("name:", dt["name"], "slug:", dt["slug"], "updated_at:", dt["updated_at"])
                print("fields:", json.dumps(dt["fields"], indent=2)[:1500])

        # Agents using the skill that binds the decision tool
        print("\n=== SKILL BINDINGS (virtual tool id) ===")
        virtual = uuid.uuid5(uuid.NAMESPACE_URL, f"decision-tool:{tool['id']}") if tool else None
        print("virtual tool id:", virtual)
        rows = (await conn.execute(text("""
            SELECT stb.skill_id, s.name AS skill_name, stb.tool_id
            FROM skill_tool_bindings stb JOIN skills s ON s.id = stb.skill_id
            WHERE stb.tool_id = :vid
        """), {"vid": virtual})).mappings().all()
        for r in rows:
            print(dict(r))

        print("\n=== AGENT TYPES ===")
        agents = (await conn.execute(text("""
            SELECT id, name, role_id, config_changed_at, input_data_type_id, output_data_type_id
            FROM agent_types WHERE name LIKE 'airline%'
        """))).mappings().all()
        for a in agents:
            print(dict(a))
            plan = (await conn.execute(text("""
                SELECT generation_status, generated_at, updated_at, fully_scripted
                FROM agent_plans WHERE agent_type_id = :aid
            """), {"aid": a["id"]})).mappings().first()
            print("   plan:", dict(plan) if plan else None)
            op = (await conn.execute(text("""
                SELECT id, status, created_at, updated_at FROM optimized_implementation_plans
                WHERE agent_type_id = :aid
            """), {"aid": a["id"]})).mappings().all()
            for o in op:
                print("   optimized:", dict(o))

    await engine.dispose()

asyncio.run(main())
