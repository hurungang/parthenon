"""Reproduction: ``save_data`` must work inside a conversation turn.

Conversation turns execute without a backing ``AgentJob`` (sessionless by
design), so the conversation id forwarded as ``session_id`` cannot satisfy
``agent_data.session_id → agent_jobs.id``.  This suite runs on PostgreSQL (real
FK enforcement) and drives the Control Center ``save-data`` / ``get-data``
handlers exactly as Communication Hub does for a conversational tool call.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from app.api.v1.internal.system_tools import (
    SystemToolRequest,
    get_data_tool,
    save_data_tool,
)
from app.core.tenant_context import TenantContext
from app.db.models.agent_data import AgentData
from app.db.models.conversations import ConversationSession

from tests.integration._strict_tenant_utils import (  # noqa: F401
    create_agent_type,
    create_two_tenants,
    db,
    make_module_schema_fixture,
)

_schema = make_module_schema_fixture()


def _ctx(tenant) -> TenantContext:
    return TenantContext(tenant_id=tenant.id, slug=tenant.slug, name=tenant.name)


async def _create_conversation_session(db, tenant_id, agent_type_id):
    conv = ConversationSession(
        tenant_id=tenant_id,
        agent_type_id=agent_type_id,
        channel="web",
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


@pytest.mark.asyncio
async def test_save_data_in_conversation_turn_persists(db) -> None:
    """A conversational save must persist even though no AgentJob exists."""
    tenant, _other = await create_two_tenants(db)
    agent_type = await create_agent_type(db, tenant.id, "conv-save-agent")
    conv = await _create_conversation_session(db, tenant.id, agent_type.id)

    # Exactly what CH forwards for a conversation turn: session_id == the
    # conversation id and conversation_session_id carries the same id.
    response = await save_data_tool(
        SystemToolRequest(
            session_id=str(conv.id),
            agent_type_id=str(agent_type.id),
            conversation_session_id=str(conv.id),
            tool_args={
                "data_name": "supabase_project_name",
                "data_value": {"value": "demo-project"},
            },
        ),
        _ctx(tenant),
        db,
    )

    assert response.result["data_name"] == "supabase_project_name"
    await db.commit()

    record = (
        await db.execute(
            select(AgentData).where(
                AgentData.data_name == "supabase_project_name",
                AgentData.tenant_id == tenant.id,
            )
        )
    ).scalar_one()
    # The conversation id must never be written into the agent_jobs FK.
    assert record.session_id is None
    assert record.conversation_session_id == conv.id
    assert record.agent_type_id == agent_type.id

    # And it is retrievable by the conversation's session id.
    fetched = await get_data_tool(
        SystemToolRequest(
            session_id=str(conv.id),
            agent_type_id=str(agent_type.id),
            conversation_session_id=str(conv.id),
            tool_args={"session_id": str(conv.id)},
        ),
        _ctx(tenant),
        db,
    )
    assert fetched.result["count"] == 1
    assert fetched.result["records"][0]["data_name"] == "supabase_project_name"


@pytest.mark.asyncio
async def test_save_data_task_agent_still_links_agent_job(db) -> None:
    """Task-agent saves keep the AgentJob FK link (no regression)."""
    from tests.integration._strict_tenant_utils import create_agent_job

    tenant, _other = await create_two_tenants(db)
    agent_type = await create_agent_type(db, tenant.id, "task-save-agent")
    job = await create_agent_job(db, tenant.id, agent_type.id)

    await save_data_tool(
        SystemToolRequest(
            session_id=str(job.id),
            agent_type_id=str(agent_type.id),
            tool_args={"data_name": "task_record", "data_value": {"n": 1}},
        ),
        _ctx(tenant),
        db,
    )
    await db.commit()

    record = (
        await db.execute(
            select(AgentData).where(
                AgentData.data_name == "task_record",
                AgentData.tenant_id == tenant.id,
            )
        )
    ).scalar_one()
    assert record.session_id == job.id
    assert record.conversation_session_id is None


@pytest.mark.asyncio
async def test_agent_data_has_conversation_session_column(db) -> None:
    """Schema guard: the agent_data table carries the conversation FK."""
    row = (
        await db.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'agent_data' "
                "AND column_name = 'conversation_session_id'"
            )
        )
    ).first()
    assert row is not None
