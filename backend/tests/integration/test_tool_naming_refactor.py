"""Integration tests for Phase 10 tool naming refactor.

Covers:
  1. System tools are NOT auto-injected into allowed_tools (task 10.3).
  2. agent_data context API returns utility____* canonical names when system tools
     are explicitly bound to a skill assigned to the agent's role.

Database:
  Uses the shared SQLite StaticPool engine from integration/conftest.py.
"""
from __future__ import annotations

import uuid
from typing import Any, AsyncGenerator
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.mcp_hub import (
    SYSTEM_SERVER_ID,
    seed_system_tools,
)
from app.services.agents.system_tool_registry import SystemToolRegistry

SYSTEM_TOOL_SAVE_DATA_ID = SystemToolRegistry.get("save_data").mcp_hub_id
SYSTEM_TOOL_SEND_NOTIFICATION_ID = SystemToolRegistry.get("send_notification").mcp_hub_id
SYSTEM_TOOL_GET_RECIPIENT_GROUP_ID = SystemToolRegistry.get("get_recipient_group").mcp_hub_id
from app.db.models.agents import AgentJob, AgentJobStatus, AgentInputType, AgentOutputType
from app.db.models.mcp_hub import McpTool
from app.services.agents.tool_naming import (
    TOOL_SEPARATOR,
    build_tool_name,
    is_system_tool,
)


# ── helpers ───────────────────────────────────────────────────────────────────


async def _get_all_tool_names(db: AsyncSession) -> list[str]:
    """Return all active McpTool names from DB."""
    rows = await db.execute(select(McpTool.name).where(McpTool.is_active.is_(True)))
    return [r[0] for r in rows.fetchall()]


# ── Task 10.2: system tool DB names use utility____ separator ─────────────────


class TestSystemToolDbNames:
    """System tools stored in DB should use utility____ naming after seed."""

    @pytest.mark.asyncio
    async def test_seeded_system_tools_use_canonical_names(
        self, db_session: AsyncSession
    ) -> None:
        await seed_system_tools(db_session)

        tool_names = await _get_all_tool_names(db_session)
        system_names = [n for n in tool_names if is_system_tool(n)]

        assert "utility____save_data" in system_names, (
            "save_data must be stored as utility____save_data"
        )
        assert "utility____send_notification" in system_names
        assert "utility____get_recipient_group" in system_names

    @pytest.mark.asyncio
    async def test_seeded_system_tools_have_original_name(
        self, db_session: AsyncSession
    ) -> None:
        await seed_system_tools(db_session)

        save_tool = await db_session.get(McpTool, SYSTEM_TOOL_SAVE_DATA_ID)
        assert save_tool is not None
        assert save_tool.name == "utility____save_data"
        assert save_tool.original_name == "save_data"


# ── Task 10.3: system tools are NOT auto-injected ────────────────────────────


class TestNoAutoInjection:
    """Verify that the context API builds allowed_tools from DB bindings only."""

    @pytest.mark.asyncio
    async def test_empty_role_has_no_system_tools(
        self, db_session: AsyncSession
    ) -> None:
        """An agent with a role that has no skill bindings should get zero allowed tools."""
        from app.api.v1.internal.agent_data import get_agent_context
        from app.db.models.agents import AgentType, AgentRole, AgentInputType, AgentOutputType

        # Create a role with no skills
        role = AgentRole(name="empty-role-test", description="No tools")
        db_session.add(role)
        await db_session.flush()

        agent_type = AgentType(
            name="TestAgent-NoTools",
            role_id=role.id,
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.auto,
        )
        db_session.add(agent_type)
        await db_session.flush()

        # Call the context endpoint directly
        context = await get_agent_context(agent_type_id=agent_type.id, db=db_session)

        # FIX-20261101-120618: the built-in inherent skills are injected into
        # EVERY agent context (gated default set — no workflow-optimization
        # authoring tools without a user-confirmed optimize run); no OTHER
        # system tool may be auto-injected.
        from app.services.agents.builtin_skills import (
            get_inherent_tool_names_for,
        )
        from app.services.agents.system_tool_registry import (
            SKILL_DISPATCHER_TOOL_NAMES,
        )

        inherent_names = get_inherent_tool_names_for(optimization_enabled=False)
        # ``load_skill`` is the always-bound lazy skill dispatcher (Phase 9),
        # so it is expected even for an empty role. Nothing else may be
        # auto-injected.
        auto_injected = [
            t for t in context.allowed_tools
            if is_system_tool(t)
            and t.split("____")[-1] not in inherent_names
            and t.split("____")[-1] not in SKILL_DISPATCHER_TOOL_NAMES
        ]
        assert auto_injected == [], (
            f"System tools were auto-injected into allowed_tools: {auto_injected}"
        )
        inherent_injected = {
            t for t in context.allowed_tools
            if t.split("____")[-1] in inherent_names
        }
        assert len(inherent_injected) == len(inherent_names)

    @pytest.mark.asyncio
    async def test_system_tools_appear_when_explicitly_bound(
        self, db_session: AsyncSession
    ) -> None:
        """System tools appear in allowed_tools when explicitly bound via a skill."""
        from app.api.v1.internal.agent_data import get_agent_context
        from app.db.models.agents import (
            AgentType,
            AgentRole,
            AgentRoleSkill,
            AgentInputType,
            AgentOutputType,
        )
        from app.db.models.skills import Skill, SkillToolBinding

        await seed_system_tools(db_session)

        # Create skill bound to utility____save_data
        skill = Skill(name="result-skill", description="Save result skill")
        db_session.add(skill)
        await db_session.flush()

        binding = SkillToolBinding(
            skill_id=skill.id,
            tool_id=SYSTEM_TOOL_SAVE_DATA_ID,
        )
        db_session.add(binding)
        await db_session.flush()

        # Create role with this skill
        role = AgentRole(name="result-role", description="Has save_data")
        db_session.add(role)
        await db_session.flush()

        role_skill = AgentRoleSkill(role_id=role.id, skill_id=skill.id)
        db_session.add(role_skill)
        await db_session.flush()

        agent_type = AgentType(
            name="TestAgent-WithSaveResult",
            role_id=role.id,
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.auto,
        )
        db_session.add(agent_type)
        await db_session.flush()

        context = await get_agent_context(agent_type_id=agent_type.id, db=db_session)

        assert "utility____save_data" in context.allowed_tools, (
            "utility____save_data must appear in allowed_tools when explicitly bound"
        )
        # send_notification and get_recipient_group were NOT bound — should be
        # absent (the FIX-20261101-120618 inherent skill tools aside).
        from app.services.agents.builtin_skills import get_inherent_tool_names

        assert "utility____send_notification" not in context.allowed_tools
        assert "utility____get_recipient_group" not in context.allowed_tools
        # The inherent (gated default) set is present for every agent.
        from app.services.agents.builtin_skills import (
            get_inherent_tool_names_for,
        )

        for bare in get_inherent_tool_names_for(optimization_enabled=False):
            assert f"utility____{bare}" in context.allowed_tools


class TestSendNotificationSystemTool:
    """Verify send_notification endpoint uses the session-bound NotificationService API."""

    @pytest.mark.asyncio
    async def test_send_notification_calls_service_with_session(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.api.v1.internal.system_tools import send_notification_tool, SystemToolRequest
        from app.core.tenant_context import TenantContext
        import app.services.notifications.notification_service as notification_module

        send_mock = AsyncMock(return_value=None)

        class FakeNotificationService:
            def __init__(self, session: AsyncSession) -> None:
                assert session is db_session

            async def send_to_group(
                self,
                group_slug: str,
                body: str,
                source_type: Any = None,
                subject: str | None = None,
                source_id: uuid.UUID | None = None,
                channel: str | None = None,
                tenant_id: uuid.UUID | None = None,
            ) -> Any:
                return await send_mock(
                    group_slug=group_slug,
                    body=body,
                    subject=subject,
                    source_type=source_type,
                    source_id=source_id,
                    channel=channel,
                    tenant_id=tenant_id,
                )

        monkeypatch.setattr(notification_module, "NotificationService", FakeNotificationService)

        req = SystemToolRequest(
            session_id=str(uuid.uuid4()),
            tool_args={
                "group_slug": "ops-team",
                "channel": "teams",
                "subject": "Alert",
                "body": "Service health degraded",
            },
        )

        resp = await send_notification_tool(
            body=req,
            tenant_ctx=TenantContext(
                tenant_id=uuid.uuid4(), slug="tenant-a", name="Tenant A"
            ),
            db=db_session,
        )

        assert resp.result["status"] == "sent"
        assert resp.result["group_slug"] == "ops-team"
        assert resp.result["channel"] == "teams"
        send_mock.assert_awaited_once()
