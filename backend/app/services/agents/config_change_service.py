"""PUSH-based plan staleness marking.

Implementation/optimization plans depend on a configuration surface that spans
several tables (agent row, agent-type bindings, bound SOP/skill content, the
role content + role bindings, and the input/output data types incl. one level
of children). Computing that surface on every read (list, detail, execution,
script advertisement) is expensive: it takes several queries per agent and is
what previously made "is this plan outdated?" checks costly.

Instead, the surfaces that can change are stamped **when they are written**:
``AgentType.config_changed_at`` is set to the change time, and plan staleness
becomes a single timestamp comparison against ``generated_at``/``updated_at``.
The fan-out (which agents are affected by a SOP/skill/role/data-type edit) is
resolved here once per write.

This module is deliberately small and dependency-free: callers invoke the
``mark_*_changed`` helpers from the existing REST / management-tool write paths
(after the changed rows are flushed).
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agent_data_type import AgentDataType
from app.db.models.agents import (
    AgentRoleSOP,
    AgentRoleSkill,
    AgentType,
    AgentTypeSopBinding,
    AgentTypeSkillBinding,
)


class AgentConfigChangeService:
    """Stamp the agents whose authored plans a configuration write invalidates."""

    @staticmethod
    def plan_stamp(plan: Any) -> datetime | None:
        """When a plan was authored: ``generated_at`` else row ``created_at``.

        Successful generation always writes ``generated_at``; a legacy/manually
        seeded row may only carry the row creation time. Never use ``updated_at``
        here: status-only updates (failures) bump it and would make an old plan
        look fresh.
        """
        if plan is None:
            return None
        return getattr(plan, "generated_at", None) or getattr(plan, "created_at", None)

    @staticmethod
    def as_utc(value: datetime | None) -> datetime | None:
        """Normalize DB-returned timestamps (SQLite is naive) for comparison."""
        if value is None:
            return None
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

    @classmethod
    def plan_is_stale(cls, plan: Any, config_changed_at: datetime | None) -> bool:
        """True when ``plan`` predates (or lacks) the last config change."""
        changed = cls.as_utc(config_changed_at)
        if plan is None or changed is None:
            return False
        authored_at = cls.as_utc(cls.plan_stamp(plan))
        return authored_at is None or authored_at < changed

    @classmethod
    def changed_after(
        cls, config_changed_at: datetime | None, reference: datetime | None
    ) -> bool:
        """True when the last config change is newer than ``reference``."""
        changed = cls.as_utc(config_changed_at)
        ref = cls.as_utc(reference)
        return changed is not None and ref is not None and changed > ref

    @staticmethod
    async def mark_agents(
        db: AsyncSession,
        agent_type_ids: Iterable[Any],
    ) -> int:
        """Stamp ``config_changed_at`` on the given agent types (one UPDATE).

        The Python-side timestamp keeps in-session ORM instances in sync, so
        callers that immediately serialize the agent row see the new value.
        """
        ids = sorted(
            {uuid.UUID(str(agent_id)) for agent_id in agent_type_ids if agent_id},
            key=str,
        )
        if not ids:
            return 0
        now = datetime.now(UTC)
        await db.execute(
            update(AgentType)
            .where(AgentType.id.in_(ids))
            .values(config_changed_at=now)
            # ``fetch`` (not ``evaluate``) synchronizes loaded instances AND
            # works with the tenant-scoping listener, which appends a
            # ``tenant_id`` criterion that Python-side evaluation cannot
            # evaluate ("Cannot evaluate column: agent_types.tenant_id").
            .execution_options(synchronize_session="fetch")
        )
        return len(ids)

    # ── Fan-out resolvers ──────────────────────────────────────────────────

    @staticmethod
    async def agent_ids_for_sop(db: AsyncSession, sop_id: uuid.UUID) -> set[uuid.UUID]:
        """Agents binding the SOP directly OR through their role."""
        direct = select(AgentTypeSopBinding.agent_type_id).where(
            AgentTypeSopBinding.sop_id == sop_id
        )
        via_role = (
            select(AgentType.id)
            .join(AgentRoleSOP, AgentRoleSOP.role_id == AgentType.role_id)
            .where(AgentRoleSOP.sop_id == sop_id)
        )
        rows = (await db.execute(direct.union(via_role))).all()
        return {row[0] for row in rows}

    @staticmethod
    async def agent_ids_for_skill(
        db: AsyncSession, skill_id: uuid.UUID
    ) -> set[uuid.UUID]:
        """Agents that can reach the skill directly, through their role, or
        through a SOP step (direct SOP binding or a role-bound SOP)."""
        return await AgentConfigChangeService.agent_ids_for_skills(db, [skill_id])

    @staticmethod
    async def agent_ids_for_skills(
        db: AsyncSession, skill_ids: Iterable[Any]
    ) -> set[uuid.UUID]:
        """Agents that can reach ANY of the given skills.

        Reachability mirrors execution: a direct skill binding, a role grant,
        or a SOP step (with the SOP bound directly or granted through the
        role). Over-stamping is deliberate — a missing stamp leaves a stale
        plan in service, which is the failure this exists to prevent.
        """
        from app.db.models.skills import SopStep

        ids = sorted({uuid.UUID(str(skill_id)) for skill_id in skill_ids if skill_id}, key=str)
        if not ids:
            return set()

        sop_ids = select(SopStep.sop_id).where(SopStep.skill_id.in_(ids))
        direct = select(AgentTypeSkillBinding.agent_type_id).where(
            AgentTypeSkillBinding.skill_id.in_(ids)
        )
        via_role = (
            select(AgentType.id)
            .join(AgentRoleSkill, AgentRoleSkill.role_id == AgentType.role_id)
            .where(AgentRoleSkill.skill_id.in_(ids))
        )
        via_bound_sop = select(AgentTypeSopBinding.agent_type_id).where(
            AgentTypeSopBinding.sop_id.in_(sop_ids)
        )
        via_role_sop = (
            select(AgentType.id)
            .join(AgentRoleSOP, AgentRoleSOP.role_id == AgentType.role_id)
            .where(AgentRoleSOP.sop_id.in_(sop_ids))
        )
        rows = (
            await db.execute(
                direct.union(via_role, via_bound_sop, via_role_sop)
            )
        ).all()
        return {row[0] for row in rows}

    @staticmethod
    async def agent_ids_for_decision_tool(
        db: AsyncSession, tool_id: uuid.UUID
    ) -> set[uuid.UUID]:
        """Agents that can reach a decision tool.

        Decision tools have no ``mcp_tools`` row; a skill binds them through
        the deterministic virtual uuid5 tool id. Any agent that can reach such
        a skill is affected by a change to the tool's definition, questions or
        contract.
        """
        from app.db.models.skills import SkillToolBinding
        from app.services.system_one.decision_tool_service import (
            decision_tool_virtual_tool_id,
        )

        virtual_id = decision_tool_virtual_tool_id(tool_id)
        rows = (
            await db.execute(
                select(SkillToolBinding.skill_id).where(
                    SkillToolBinding.tool_id == virtual_id
                )
            )
        ).all()
        return await AgentConfigChangeService.agent_ids_for_skills(
            db, [row[0] for row in rows]
        )

    @staticmethod
    async def agent_ids_for_role(
        db: AsyncSession, role_id: uuid.UUID
    ) -> set[uuid.UUID]:
        rows = (
            await db.execute(select(AgentType.id).where(AgentType.role_id == role_id))
        ).all()
        return {row[0] for row in rows}

    @staticmethod
    async def agent_ids_for_data_type(
        db: AsyncSession, data_type_id: uuid.UUID
    ) -> set[uuid.UUID]:
        """Agents using the data type as input/output, or using a PARENT that
        references it as a child (one level — the product's nesting limit).

        Also fans out through DECISION TOOLS that reference the type: an agent
        bound to a skill whose decision tool consumes this type is affected
        even though the agent itself never references the type.
        """
        affected: set[uuid.UUID] = {data_type_id}
        parent_rows = (
            await db.execute(select(AgentDataType.id, AgentDataType.fields))
        ).all()
        for parent_id, fields in parent_rows:
            for field in fields or []:
                if not isinstance(field, dict):
                    continue
                child_ref = field.get("child_data_type_id")
                if not child_ref:
                    continue
                try:
                    if uuid.UUID(str(child_ref)) == data_type_id:
                        affected.add(parent_id)
                        break
                except (TypeError, ValueError):
                    continue

        rows = (
            await db.execute(
                select(AgentType.id).where(
                    or_(
                        AgentType.input_data_type_id.in_(affected),
                        AgentType.output_data_type_id.in_(affected),
                    )
                )
            )
        ).all()
        affected_agents: set[uuid.UUID] = {row[0] for row in rows}

        from app.db.models.decision_tools import DecisionTool

        tool_rows = (
            await db.execute(
                select(DecisionTool.id).where(
                    or_(
                        DecisionTool.input_data_type_id.in_(affected),
                        # Legacy reference: kept protected until removed.
                        DecisionTool.output_data_type_id.in_(affected),
                    )
                )
            )
        ).all()
        for (tool_id,) in tool_rows:
            affected_agents |= await AgentConfigChangeService.agent_ids_for_decision_tool(
                db, tool_id
            )
        return affected_agents

    # ── Convenience markers ────────────────────────────────────────────────

    @classmethod
    async def mark_sop_changed(cls, db: AsyncSession, sop_id: uuid.UUID) -> int:
        return await cls.mark_agents(db, await cls.agent_ids_for_sop(db, sop_id))

    @classmethod
    async def mark_skill_changed(cls, db: AsyncSession, skill_id: uuid.UUID) -> int:
        return await cls.mark_agents(db, await cls.agent_ids_for_skill(db, skill_id))

    @classmethod
    async def mark_role_changed(cls, db: AsyncSession, role_id: uuid.UUID) -> int:
        return await cls.mark_agents(db, await cls.agent_ids_for_role(db, role_id))

    @classmethod
    async def mark_data_type_changed(
        cls, db: AsyncSession, data_type_id: uuid.UUID
    ) -> int:
        return await cls.mark_agents(
            db, await cls.agent_ids_for_data_type(db, data_type_id)
        )

    @classmethod
    async def mark_decision_tool_changed(
        cls, db: AsyncSession, tool_id: uuid.UUID
    ) -> int:
        """Stamp every agent that reaches the decision tool (skill/role/SOP)."""
        return await cls.mark_agents(
            db, await cls.agent_ids_for_decision_tool(db, tool_id)
        )
