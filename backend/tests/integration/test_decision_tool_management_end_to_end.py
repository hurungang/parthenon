"""Decision-tool management-tool surface (Control Center Assistant).

Covers the bug/feature: the assistant had no knowledge of Decision Tools and
the management MCP toolset had no way to create one, so it could not use the
cheaper, typed-output decision pathway while creating agents.

These tests lock down:
- the four ``decision_tool`` management tools + parity (``system::decision_tools``);
- the knowledge corpus entries and seeder guidance;
- an end-to-end create → list → get → update through the real CC handlers,
  including the ``enabled_models`` discovery returned by ``list_decision_tools``.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_service_certificate
from app.db.models.agent_data_type import AgentDataType
from app.db.models.system_one_provider_config import SystemOneProviderConfig
from app.db.models.tenant import Tenant
from app.db.session import get_db
from app.main import create_app
from app.services.agents.system_tool_registry import SystemToolRegistry


# ── Surface / knowledge invariants ─────────────────────────────────────────


def test_decision_tool_management_tools_and_parity() -> None:
    parity = SystemToolRegistry.get_parity_map()
    assert parity["create_decision_tool"] == ("system::decision_tools", "create")
    assert parity["update_decision_tool"] == ("system::decision_tools", "update")
    assert parity["list_decision_tools"] == ("system::decision_tools", "read")
    assert parity["get_decision_tool"] == ("system::decision_tools", "read")
    assert "delete_decision_tool" not in parity


def test_decision_tool_knowledge_is_retrievable() -> None:
    from app.services.agents.assistant_knowledge import search_knowledge

    results = search_knowledge(
        "decision tool cheaper typed output vs normal LLM model", top_k=5
    )
    ids = {r["id"] for r in results}
    assert "decision-tools" in ids
    text = " ".join(r["rule_text"] for r in results).lower()
    assert "cheaper" in text and "typed" in text
    assert "when to use" in text or "use a decision tool" in text


def test_decision_model_provider_knowledge_is_retrievable() -> None:
    from app.services.agents.assistant_knowledge import search_knowledge

    results = search_knowledge(
        "decision model provider enabled models availability", top_k=5
    )
    assert any(r["id"] == "decision-model-providers" for r in results)


def test_seeder_instructions_teach_decision_tools() -> None:
    from app.services.agents.assistant_seeder import (
        ASSISTANT_SYSTEM_INSTRUCTION,
        MANAGEMENT_SKILL_INSTRUCTIONS,
    )

    combined = f"{ASSISTANT_SYSTEM_INSTRUCTION}\n{MANAGEMENT_SKILL_INSTRUCTIONS}"
    lowered = combined.lower()
    assert "decision tool" in lowered
    assert "cheaper" in lowered and "typed" in lowered
    assert "decision____" in combined
    assert "list_decision_tools" in combined
    assert "decision_model_availability_id" in combined


# ── End-to-end through the CC handlers ─────────────────────────────────────


def _bypass_service_cert():
    async def override():
        return {"cert_type": "service", "service_name": "test-service"}

    return override


@pytest_asyncio.fixture
async def authed_client(test_engine):
    app = create_app()
    app.dependency_overrides[require_service_certificate] = _bypass_service_cert()

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
def allow_all(monkeypatch: pytest.MonkeyPatch):
    from app.api.v1.internal import management_tools

    async def _allow(db, user_sub, resource_type, action, tenant_id):
        return None

    monkeypatch.setattr(management_tools, "_authorize", _allow)


async def _post(client: AsyncClient, tool_name: str, body: dict):
    return await client.post(
        f"/api/v1/internal/management-tools/{tool_name}",
        json={
            "session_id": str(uuid.uuid4()),
            "user_sub": "user-1",
            "tool_args": body,
        },
    )


async def _seed_provider_and_types(test_engine) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create an enabled decision model + input/output data types (root tenant)."""
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as session:
        root = (
            await session.execute(
                select(Tenant).where(Tenant.is_system_tenant.is_(True))
            )
        ).scalar_one()
        suffix = uuid.uuid4().hex[:8]
        provider = SystemOneProviderConfig(
            tenant_id=root.id,
            display_name=f"decision-provider-{suffix}",
            base_url="http://localhost:9999",
            default_model="jev-latest",
            encrypted_api_key="encrypted-placeholder",
            enabled=True,
            enabled_models=["jev-latest"],
        )
        input_type = AgentDataType(
            tenant_id=root.id,
            name=f"decision-input-{suffix}",
            slug=f"decision-input-{suffix}",
            schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            schema_version=2,
            is_guided_representable=True,
            fields=[{"name": "text", "type": "string", "required": True}],
        )
        output_type = AgentDataType(
            tenant_id=root.id,
            name=f"decision-output-{suffix}",
            slug=f"decision-output-{suffix}",
            schema={
                "type": "object",
                "properties": {"approved": {"type": "boolean"}},
                "required": ["approved"],
            },
            schema_version=2,
            is_guided_representable=True,
            fields=[{"name": "approved", "type": "boolean", "required": True}],
        )
        session.add_all([provider, input_type, output_type])
        await session.commit()
        return root.id, input_type.id, output_type.id


@pytest.mark.asyncio
async def test_decision_tool_create_list_get_update(
    authed_client: AsyncClient, allow_all, test_engine
) -> None:
    _, input_type_id, output_type_id = await _seed_provider_and_types(test_engine)

    # LIST discovers the enabled decision models (authoring catalogue).
    listed = await _post(authed_client, "list_decision_tools", {})
    assert listed.status_code == 200, listed.text
    result = listed.json()["result"]
    enabled_models = result["enabled_models"]
    assert enabled_models, "expected the seeded enabled decision model"
    availability_id = enabled_models[0]["availability_id"]

    name = f"severity-decision-{uuid.uuid4().hex[:8]}"
    created = await _post(
        authed_client,
        "create_decision_tool",
        {
            "name": name,
            "data": {
                "purpose": "Decide whether an incident is approved for auto-remediation.",
                "input_data_type_id": str(input_type_id),
                "output_data_type_id": str(output_type_id),
                "decision_model_availability_id": availability_id,
                "act_threshold": 0.85,
                "confirm_threshold": 0.6,
            },
        },
    )
    assert created.status_code == 200, created.text
    record = created.json()["result"]["record"]
    tool_id = record["id"]
    assert record["name"] == name
    assert record["status"] == "active"
    assert record["enabled"] is True
    assert record["ready"] is True
    assert record["decision_model_availability_id"] == availability_id
    assert record["input_data_type"]["id"] == str(input_type_id)
    assert record["output_data_type"]["id"] == str(output_type_id)
    # Description is auto-generated from the definition.
    assert "Decision tool" in record["description"]

    # LIST includes the new record.
    listed = await _post(authed_client, "list_decision_tools", {})
    assert listed.status_code == 200, listed.text
    assert any(r["id"] == tool_id for r in listed.json()["result"]["records"])

    # GET by id resolves the exact record.
    got = await _post(authed_client, "get_decision_tool", {"id": tool_id})
    assert got.status_code == 200, got.text
    assert got.json()["result"]["record"]["purpose"].startswith("Decide whether")

    # UPDATE the definition; name stays immutable.
    updated = await _post(
        authed_client,
        "update_decision_tool",
        {
            "id": tool_id,
            "data": {
                "purpose": "Updated purpose.",
                "status": "draft",
                "enabled": False,
            },
        },
    )
    assert updated.status_code == 200, updated.text
    updated_record = updated.json()["result"]["record"]
    assert updated_record["purpose"] == "Updated purpose."
    assert updated_record["status"] == "draft"
    assert updated_record["enabled"] is False


@pytest.mark.asyncio
async def test_skill_can_bind_a_decision_tool_by_canonical_name(
    authed_client: AsyncClient, allow_all, test_engine
) -> None:
    """The created decision tool is consumable like any tool: bind it to a
    skill via ``decision____<name>`` (no raw virtual id needed)."""
    from app.services.system_one.decision_tool_service import (
        decision_tool_virtual_tool_id,
    )

    _, input_type_id, output_type_id = await _seed_provider_and_types(test_engine)
    listed = await _post(authed_client, "list_decision_tools", {})
    availability_id = listed.json()["result"]["enabled_models"][0]["availability_id"]

    name = f"triage-decision-{uuid.uuid4().hex[:8]}"
    created = await _post(
        authed_client,
        "create_decision_tool",
        {
            "name": name,
            "data": {
                "input_data_type_id": str(input_type_id),
                "output_data_type_id": str(output_type_id),
                "decision_model_availability_id": availability_id,
            },
        },
    )
    assert created.status_code == 200, created.text
    tool_record = created.json()["result"]["record"]

    skill = await _post(
        authed_client,
        "create_skill",
        {
            "name": f"skill-{uuid.uuid4().hex[:8]}",
            "data": {"tool_names": [f"decision____{name}"]},
        },
    )
    assert skill.status_code == 200, skill.text
    bindings = skill.json()["result"]["record"]["tool_bindings"]
    assert len(bindings) == 1
    assert bindings[0]["name"] == f"decision____{name}"
    assert bindings[0]["server_slug"] == "decision"
    assert bindings[0]["tool_id"] == str(
        decision_tool_virtual_tool_id(uuid.UUID(tool_record["id"]))
    )


@pytest.mark.asyncio
async def test_create_decision_tool_rejects_unknown_model(
    authed_client: AsyncClient, allow_all, test_engine
) -> None:
    _, input_type_id, output_type_id = await _seed_provider_and_types(test_engine)

    response = await _post(
        authed_client,
        "create_decision_tool",
        {
            "name": f"bad-model-{uuid.uuid4().hex[:8]}",
            "data": {
                "input_data_type_id": str(input_type_id),
                "output_data_type_id": str(output_type_id),
                "decision_model_availability_id": "does-not-exist",
            },
        },
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "validation_failed"
    assert detail["problems"][0]["field"] == "decision_model_availability_id"


def test_decision_tools_live_in_the_agent_visibility_model() -> None:
    """Decision tools surface as ``decision____<name>`` virtual tools, so the
    existing skill→role→agent-type consumption model applies unchanged."""
    from app.services.agents.tool_naming import build_tool_name

    assert build_tool_name("decision", "severity-decision") == (
        "decision____severity-decision"
    )
