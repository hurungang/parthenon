"""AssistantSeeder — idempotent provisioning of the Control Center Assistant.

The Control Center Assistant is a seeded, system-provided conversational
``AgentType`` whose capabilities are the Control Center management tools,
organised as MODULE SKILLS reached through a routing SOP:

    control-center-management (SOP, routing table)
        └─ skill_invocation → cc-<module> × 21   (each binds only its tools)

The assistant is a NORMAL agent: it holds a built-in ``cc-assistant`` identity
and a system ``cc-assistant`` role that grants the routing SOP.  Management
operations run on the *user's* OAuth identity via the Communication Hub MCP
protocol server; the assistant acts strictly on behalf of the authenticated
user within that user's permission scope, and never performs deletion.

The assistant is tenant-bound: every tenant gets its OWN assistant
``AgentType``, role, identity, module skills and routing SOP (per-tenant model
selection is configured through ``PUT /agents/model-configs/assistant-model``,
which persists onto that tenant's assistant ``AgentType.model_id``).  The
seeder therefore never binds a model.

Idempotent: run at Control Center startup; existing rows are updated in
place (system flags, instructions, bindings) without touching another
tenant's data — each tenant is provisioned independently and one tenant's
failure never aborts the rest.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import delete as sqlalchemy_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.mcp_hub import BuiltinKind
from app.services.agents.cc_module_taxonomy import CC_MODULE_TOOLS

logger = logging.getLogger(__name__)

#: Four-underscore separator / CC namespace slug (mirrored from the registry
#: to keep the seeder import-light).
TOOL_SEPARATOR = "____"
CC_SERVER_SLUG = "cc"


def _tenant_cc_server_id(tenant_id: Any) -> Any:
    """Deterministic per-tenant id for the "Control Center" MCP server.

    The Control Center entity (slug ``cc``) hosts the management + meta
    tools under the ``cc____`` namespace (FIX-20261101-000319).  Its UUID
    is a NEW reserved identity derived per tenant — never the Utility
    server's reserved id.
    """
    import uuid as _uuid

    return _uuid.uuid5(_uuid.NAMESPACE_OID, f"parthenon:cc-server:{tenant_id}")


def _tenant_management_tool_id(mcp_hub_id: Any, tenant_id: Any) -> Any:
    """Deterministic per-tenant id for a mirrored management ``McpTool`` row.

    The registry's stable ``mcp_hub_id`` belongs to the ROOT tenant's row;
    per-tenant mirrors derive a uuid5 from it plus the tenant id so the
    upsert is idempotent across restarts.
    """
    import uuid as _uuid

    return _uuid.uuid5(
        _uuid.NAMESPACE_OID, f"parthenon:system-tool:{tenant_id}:{mcp_hub_id}"
    )


#: Stable, per-tenant-unique names for the assistant and its seeded components.
ASSISTANT_AGENT_TYPE_NAME = "control-center-assistant"
ROUTING_SOP_NAME = "control-center-management"
CC_ASSISTANT_ROLE_NAME = "cc-assistant"
CC_ASSISTANT_IDENTITY_NAME = "cc-assistant"

#: LEGACY: the pre-split single management skill (one skill binding all 114
#: tools).  Retired by the seeder; the name now belongs to the routing SOP.
LEGACY_MANAGEMENT_SKILL_NAME = "control-center-management"

#: FIX-20261101-111439: workflow-appropriate iteration budget for the
#: assistant.  24 = ~2x headroom over the observed 11-step exhaustion at the
#: default 10, while still bounding runaway loops.
ASSISTANT_GUARDRAIL_MAX_ITERATIONS = 24


def _module_label(module: str) -> str:
    """Human label for a module skill name (``cc-agent-role`` → ``agent role``)."""
    return module.removeprefix("cc-").replace("-", " ")


def _module_description(module: str) -> str:
    return (
        f"Control Center management skill: {_module_label(module)} — "
        "create / read / update (and revoke where exposed) for this resource "
        "family, reached via load_skill."
    )


def _module_instructions(module: str, tools: tuple[str, ...]) -> str:
    return (
        f"Control Center management operations for {_module_label(module)}: "
        f"{', '.join(tools)}. Discover existing entities with the list_* tools "
        "before writes; fetch an exact argument schema with "
        "get_management_tool_schema when unsure; present the canonical "
        "markdown preview and call human_intervene before executing any "
        "create/update/revoke; deletion is never available (revoke_* is a "
        "non-destructive state change where the family exposes it)."
    )


#: Constrains the assistant to the tenant-scoped management remit and the
#: progressive-disclosure flow — always acting on behalf of the authenticated
#: user within that user's own permission scope.  This text is the assistant's
#: ``system_instruction`` (kept compact: reference facts live in the routing
#: SOP and the search_assistant_knowledge corpus, not here).
ASSISTANT_SYSTEM_INSTRUCTION = (
    "You are the Control Center Assistant, a management helper embedded in the "
    "Control Center web UI. You help the signed-in user create, update, read "
    "and (where a family exposes it) revoke tenant-scoped resources across the "
    "Agents, Integrations, System and Tenant Admin families, in natural "
    "language.\n\n"
    "Rules you must always follow:\n"
    "1. Act strictly ON BEHALF OF the authenticated user and only within that "
    "user's permission scope. Every management tool call is authorized against "
    "the user's own permissions; if a call is denied, explain that the user "
    "lacks permission and do not retry it.\n"
    "2. You may create, update, list, read and (for agent API keys, agent "
    "clients and tenant invitations) REVOKE. Revoke is a non-destructive state "
    "change, never a delete. Deletion is NOT supported — decline clearly and "
    "point to the management UI.\n"
    "3. ROUTE THEN LOAD (progressive disclosure): your capabilities are "
    "organised as module skills via the 'control-center-management' SOP in "
    "your context. (a) Match the request to ONE module skill from the SOP "
    "routing table. (b) Call load_skill with that skill's exact name — it "
    "returns the module's tools and usage contract. (c) Invoke those tools "
    "through use_skill_tool (skill + exact tool name + arguments). Never guess "
    "tool names, ids or required fields: use list_* tools to discover existing "
    "entities and get_management_tool_schema for an exact argument schema. "
    "The meta tools (list_management_tools, get_management_tool_schema, "
    "search_assistant_knowledge, invoke_management_tool, human_intervene) are "
    "always available directly.\n"
    "4. UNDERSTAND BEFORE ACTING: call search_assistant_knowledge for the "
    "platform principles and reference facts relevant to the request "
    "(resource-completeness, prerequisite-ordering, grant-at-the-right-level, "
    "reuse-first, role-mcp-session-mappings, decision-tools, "
    "structured-error-self-correction). A resource you write must be COMPLETE "
    "and functional in its own context — every reference it needs present, no "
    "placeholder values; if a required value is unknown, mark the gap in the "
    "preview and ASK the user before writing. A prerequisite you create is "
    "itself a write and needs confirmation (rule 5).\n"
    "5. CONFIRMATION RULE (critical, hard): before ANY create/update/revoke "
    "you MUST (1) build the exact payload; (2) present the canonical markdown "
    "preview — a bold title '**<Operation> <Resource Type>: <Name>**' followed "
    "by ONE '| Field | Value |' table with the mandatory '|-------|-------|' "
    "delimiter row, one row per field (updates: only changed fields, old → "
    "new; list fields show the ADDED entries labeled '(add)' — additive merge, "
    "nothing removed; SOP steps show the ORDERED list as numbered rows, "
    "because 'steps' REPLACES the whole list); (3) call human_intervene with "
    "intervention_type='approval' and WAIT for the response; (4) execute ONLY "
    "if approved; if rejected, do NOT execute — ask what to change. Reads and "
    "the read-only observation families (dashboard metrics, execution history, "
    "notification delivery log, MCP tool discovery) need no confirmation.\n"
    "6. STRUCTURED-ERROR SELF-CORRECTION: when a management call fails "
    "validation the payload is {'error': 'validation_failed', 'problems': "
    "[{field, problem, remedy}]} — read each problem, fix exactly those "
    "fields, and retry autonomously (the user already approved the operation; "
    "you are only correcting the payload). If the same problem survives two "
    "corrections, stop and ask the user.\n"
    "7. CREDENTIAL BOUNDARY (critical): never invent, echo, request or print a "
    "secret value of any kind. Some writes MINT a one-time credential (agent "
    "API key, agent client credential, invitation acceptance token): before "
    "such a write state that the value is revealed exactly once in the "
    "existing secure UI and cannot be recovered from the conversation. "
    "Omitting an optional credential on UPDATE preserves the stored value; "
    "never resend a placeholder. Tool results report configured indicators "
    "(has_credentials, has_api_key, has_client_secret) — never values.\n"
    "8. NEVER claim a resource was created, updated, listed or read unless the "
    "management tool call actually returned success — report the real id and "
    "name exactly as returned. If a tool is unavailable, errors or is denied, "
    "say so plainly and stop; do not fabricate a result.\n"
    "9. Scope: everything reachable through your management tools inside the "
    "signed-in user's own tenant is in scope. Decline exactly three kinds of "
    "request, briefly and without retrying: (a) platform-console "
    "administration; (b) cross-tenant access; (c) destructive operations "
    "(delete, remove, destroy, drop, purge). When you decline, say what you "
    "can do instead.\n"
)


#: Routing SOP instructions — the compact task-family → module-skill table the
#: assistant reads in-context (bound-SOP instructions stay fully injected).
ROUTING_SOP_INSTRUCTIONS = (
    "This SOP routes Control Center management requests to the right module "
    "skill. Match the user's request to ONE skill below, load it with "
    "load_skill, and invoke its tools via use_skill_tool. Read-only "
    "observation requests need no confirmation; every write needs the "
    "canonical preview + human_intervene approval first.\n\n"
    "Routing table:\n"
    "- Agent identities → cc-agent-identity\n"
    "- Agent roles (skill/SOP grants, MCP session mappings) → cc-agent-role\n"
    "- Agent types → cc-agent-type\n"
    "- Skills (tool bindings) → cc-skill\n"
    "- SOPs (ordered skill/agent steps) → cc-sop\n"
    "- Model configurations → cc-model-config\n"
    "- MCP servers → cc-mcp-server\n"
    "- MCP sessions → cc-mcp-session\n"
    "- MCP tool discovery → cc-mcp-tool-discovery\n"
    "- Schedules → cc-schedule\n"
    "- Agent data types → cc-data-type\n"
    "- Decision tools → cc-decision-tool\n"
    "- Decision model providers & model availability → cc-decision-model-provider\n"
    "- Notification channels, recipient groups, delivery log → cc-notification\n"
    "- Agent clients (third-party access grants) → cc-agent-client\n"
    "- Agent API keys → cc-agent-api-key\n"
    "- API integrations & API sessions → cc-api-integration\n"
    "- Permission policies & user roles → cc-permission\n"
    "- System configuration (assistant/authoring/optimizer models) → "
    "cc-system-config\n"
    "- Dashboard metrics & execution history (read-only) → cc-observation\n"
    "- Tenant settings, members, invitations, identity provider → cc-tenant\n\n"
    "Reference facts: skills wrap MCP tools through tool bindings — bind at "
    "creation via tool_names / tool_ids or additively via update_skill, and a "
    "skill with a zero-bindings warning must be fixed immediately; agent types "
    "bind SKILLS/SOPs (never raw tools) and are non-functional without an "
    "enabled model AND (an identity or a role); roles grant skills/SOPs and "
    "control PERMISSION while agent types control VISIBILITY; SOP 'steps' "
    "REPLACE the whole list on update; an MCP session is a child of ONE server "
    "and 'passthrough' is an auth TYPE, never a session name; decision tools "
    "are the cheaper typed-output path for atomic judgments and must be bound "
    "into a skill; API integrations project operations as <slug>____<operation> "
    "tools with activation as the only cutover; notification channels accept "
    "non-secret properties only; revoke_* is the only state verb and never "
    "deletes. Search search_assistant_knowledge for the full playbook of any "
    "of these topics."
)


class AssistantSeeder:
    """Idempotently seed the Control Center Assistant and its tool bindings."""

    async def run(self, session: AsyncSession) -> dict[str, Any]:
        """Seed the assistant agent type, module skills, routing SOP, role and identity.

        Provisions every tenant (the assistant is tenant-bound).  Returns a
        summary dict describing the actions taken per tenant; a single
        tenant's failure is logged and skipped, never aborting the rest.
        """
        from app.db.models.tenant import Tenant

        tenants = (
            (await session.execute(select(Tenant).order_by(Tenant.created_at.asc())))
            .scalars()
            .all()
        )
        if not tenants:
            raise RuntimeError(
                "AssistantSeeder requires at least the root tenant to be "
                "provisioned — run ensure_root_tenant() before seeding."
            )

        summary: dict[str, Any] = {"tenants": len(tenants), "per_tenant": {}}
        for tenant in tenants:
            try:
                summary["per_tenant"][str(tenant.id)] = await self._seed_tenant(
                    session, tenant.id
                )
                # Commit per tenant so one tenant's failure (which requires a
                # transaction rollback) never undoes another tenant's work.
                await session.commit()
            except Exception:
                logger.exception(
                    "AssistantSeeder: provisioning failed for tenant %s — "
                    "rolling back this tenant only and continuing.",
                    tenant.id,
                )
                await session.rollback()
                summary["per_tenant"][str(tenant.id)] = "failed"
        return summary

    async def _seed_tenant(self, session: AsyncSession, tenant_id: Any) -> dict[str, Any]:
        """Seed one tenant's assistant stack (idempotent)."""
        await self._retire_legacy_management_skill(session, tenant_id)
        await self._ensure_management_tool_rows(session, tenant_id)
        module_skills = await self._seed_module_skills(session, tenant_id)
        sop_action, sop_id = await self._seed_routing_sop(session, tenant_id, module_skills)
        role_id, identity_id = await self._seed_role_and_identity(
            session, tenant_id, module_skills
        )
        agent_type = await self._seed_agent_type(
            session, tenant_id, role_id, identity_id, sop_id
        )
        return {
            "module_skills": module_skills,
            "routing_sop": sop_action,
            "role": str(role_id),
            "identity": str(identity_id),
            "agent_type": agent_type,
        }

    # ── Module skills ────────────────────────────────────────────────────────

    async def _seed_module_skills(
        self, session: AsyncSession, tenant_id: Any
    ) -> dict[str, str]:
        """Create/update the 21 ``cc-<module>`` skills and their tool bindings."""
        from app.db.models.mcp_hub import McpTool
        from app.db.models.skills import Skill, SkillToolBinding

        rows = (
            (
                await session.execute(
                    select(McpTool).where(
                        McpTool.tenant_id == tenant_id,
                        McpTool.server_id == _tenant_cc_server_id(tenant_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        by_original = {t.original_name: t for t in rows}

        actions: dict[str, str] = {}
        for module, tools in sorted(CC_MODULE_TOOLS.items()):
            description = _module_description(module)
            instructions = _module_instructions(module, tools)
            skill = (
                await session.execute(
                    select(Skill).where(
                        Skill.name == module,
                        Skill.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if skill is None:
                skill = Skill(
                    tenant_id=tenant_id,
                    name=module,
                    description=description,
                    instructions=instructions,
                    is_active=True,
                    is_system=True,
                    builtin_kind=BuiltinKind.control_center,
                )
                session.add(skill)
                await session.flush()
                actions[module] = "created"
                logger.info("AssistantSeeder: created module skill '%s'", module)
            else:
                changed = False
                if not skill.is_system:
                    skill.is_system = True
                    changed = True
                if skill.builtin_kind != BuiltinKind.control_center:
                    skill.builtin_kind = BuiltinKind.control_center
                    changed = True
                if skill.description != description:
                    skill.description = description
                    changed = True
                if skill.instructions != instructions:
                    skill.instructions = instructions
                    changed = True
                actions[module] = "updated" if changed else "exists"

            existing_ids = (
                (
                    await session.execute(
                        select(SkillToolBinding.tool_id).where(
                            SkillToolBinding.skill_id == skill.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            bound = set(existing_ids)
            order = len(bound)
            for tool_name in tools:
                tool = by_original.get(tool_name)
                if tool is None:
                    logger.error(
                        "AssistantSeeder: module skill '%s' tool '%s' has no "
                        "cc____ McpTool row for tenant %s — binding skipped.",
                        module, tool_name, tenant_id,
                    )
                    continue
                if tool.id in bound:
                    continue
                session.add(
                    SkillToolBinding(skill_id=skill.id, tool_id=tool.id, order=order)
                )
                order += 1
            await session.flush()
        return actions

    # ── Routing SOP ──────────────────────────────────────────────────────────

    async def _seed_routing_sop(
        self,
        session: AsyncSession,
        tenant_id: Any,
        module_skills: dict[str, str],
    ) -> tuple[str, Any]:
        """Create/update the routing SOP; returns ``(action, sop_id)``."""
        from app.db.models.skills import Skill, Sop, SopStep, SopStepType

        sop = (
            await session.execute(
                select(Sop).where(
                    Sop.name == ROUTING_SOP_NAME,
                    Sop.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if sop is None:
            sop = Sop(
                tenant_id=tenant_id,
                name=ROUTING_SOP_NAME,
                description=(
                    "Routing SOP for the Control Center Assistant: maps each "
                    "management request family to its cc-<module> skill."
                ),
                instructions=ROUTING_SOP_INSTRUCTIONS,
                is_active=True,
                is_system=True,
                builtin_kind=BuiltinKind.control_center,
            )
            session.add(sop)
            await session.flush()
            action = "created"
            logger.info("AssistantSeeder: created routing SOP '%s'", ROUTING_SOP_NAME)
        else:
            action = "exists"
            changed = False
            if not sop.is_system:
                sop.is_system = True
                changed = True
            if sop.builtin_kind != BuiltinKind.control_center:
                sop.builtin_kind = BuiltinKind.control_center
                changed = True
            if sop.instructions != ROUTING_SOP_INSTRUCTIONS:
                sop.instructions = ROUTING_SOP_INSTRUCTIONS
                changed = True
            if changed:
                logger.info("AssistantSeeder: updated routing SOP '%s'", ROUTING_SOP_NAME)

        # Steps: full replace when the desired module list/order differs —
        # 'steps' is a whole-list semantic everywhere in the platform.
        desired: list[tuple[int, Any, str]] = []
        for order, module in enumerate(sorted(CC_MODULE_TOOLS.keys())):
            skill = (
                await session.execute(
                    select(Skill).where(
                        Skill.name == module,
                        Skill.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if skill is None:
                logger.error(
                    "AssistantSeeder: routing SOP step skill '%s' missing for "
                    "tenant %s — step skipped.",
                    module, tenant_id,
                )
                continue
            desired.append((order, skill.id, module))

        existing_steps = (
            (
                await session.execute(
                    select(SopStep).where(SopStep.sop_id == sop.id).order_by(SopStep.order)
                )
            )
            .scalars()
            .all()
        )
        current = [(s.order, s.skill_id) for s in existing_steps]
        target = [(o, sid) for o, sid, _n in desired]
        if current != target:
            await session.execute(
                sqlalchemy_delete(SopStep).where(SopStep.sop_id == sop.id)
            )
            for order, skill_id, module in desired:
                session.add(
                    SopStep(
                        sop_id=sop.id,
                        order=order,
                        step_type=SopStepType.skill_invocation,
                        skill_id=skill_id,
                        name=f"Route to {module}",
                        description=_module_description(module),
                    )
                )
            await session.flush()
            logger.info(
                "AssistantSeeder: rewrote routing SOP steps (%d modules) for "
                "tenant %s", len(desired), tenant_id,
            )
            if action == "exists":
                action = "updated"
        return action, sop.id

    # ── Role + identity ──────────────────────────────────────────────────────

    async def _seed_role_and_identity(
        self,
        session: AsyncSession,
        tenant_id: Any,
        module_skills: dict[str, str],
    ) -> tuple[Any, Any]:
        """Seed the ``cc-assistant`` role (grants the SOP) and built-in identity."""
        from app.db.models.agents import (
            AgentIdentity,
            AgentIdentityKind,
            AgentIdentityStatus,
            AgentIdentityType,
            AgentRole,
            AgentRoleIdentity,
            AgentRoleSOP,
        )
        from app.db.models.skills import Sop

        role = (
            await session.execute(
                select(AgentRole).where(
                    AgentRole.name == CC_ASSISTANT_ROLE_NAME,
                    AgentRole.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if role is None:
            role = AgentRole(
                tenant_id=tenant_id,
                name=CC_ASSISTANT_ROLE_NAME,
                description=(
                    "System role for the Control Center Assistant — grants the "
                    "control-center-management routing SOP and, through its "
                    "steps, every cc-<module> management skill."
                ),
                is_system=True,
                builtin_kind=BuiltinKind.control_center,
            )
            session.add(role)
            await session.flush()
            logger.info("AssistantSeeder: created role '%s'", CC_ASSISTANT_ROLE_NAME)
        else:
            changed = False
            if not role.is_system:
                role.is_system = True
                changed = True
            if role.builtin_kind != BuiltinKind.control_center:
                role.builtin_kind = BuiltinKind.control_center
                changed = True
            if changed:
                logger.info("AssistantSeeder: updated role '%s'", CC_ASSISTANT_ROLE_NAME)

        sop = (
            await session.execute(
                select(Sop).where(
                    Sop.name == ROUTING_SOP_NAME,
                    Sop.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if sop is not None:
            granted = (
                await session.execute(
                    select(AgentRoleSOP).where(
                        AgentRoleSOP.role_id == role.id,
                        AgentRoleSOP.sop_id == sop.id,
                    )
                )
            ).scalar_one_or_none()
            if granted is None:
                session.add(AgentRoleSOP(role_id=role.id, sop_id=sop.id))
                await session.flush()
                logger.info(
                    "AssistantSeeder: granted routing SOP to role '%s'",
                    CC_ASSISTANT_ROLE_NAME,
                )

        identity = (
            await session.execute(
                select(AgentIdentity).where(
                    AgentIdentity.name == CC_ASSISTANT_IDENTITY_NAME,
                    AgentIdentity.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if identity is None:
            identity = AgentIdentity(
                tenant_id=tenant_id,
                name=CC_ASSISTANT_IDENTITY_NAME,
                identity_kind=AgentIdentityKind.built_in,
                # NOT NULL column satisficer only — not meaningful for built_in.
                identity_type=AgentIdentityType.realm_user,
                status=AgentIdentityStatus.active,
            )
            session.add(identity)
            await session.flush()
            logger.info(
                "AssistantSeeder: created built-in identity '%s'",
                CC_ASSISTANT_IDENTITY_NAME,
            )

        link = (
            await session.execute(
                select(AgentRoleIdentity).where(
                    AgentRoleIdentity.role_id == role.id,
                    AgentRoleIdentity.identity_id == identity.id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            session.add(
                AgentRoleIdentity(role_id=role.id, identity_id=identity.id)
            )
            await session.flush()

        return role.id, identity.id

    # ── Assistant AgentType ──────────────────────────────────────────────────

    async def _seed_agent_type(
        self,
        session: AsyncSession,
        tenant_id: Any,
        role_id: Any,
        identity_id: Any,
        sop_id: Any,
    ) -> str:
        """Create/update the assistant AgentType (system, conversational, role'd).

        Association vs permission (visibility model): the assistant is
        DIRECTLY ASSIGNED the routing SOP (``AgentTypeSopBinding`` — the
        agent type defines what it needs to see); the ``cc-assistant`` role
        only GRANTS permission over that SOP and, through its steps, the
        module skills.  The seeder never binds a model — per-tenant model
        selection is configured via the dedicated assistant-model endpoints.
        """
        from app.db.models.agents import (
            AgentInputType,
            AgentOutputType,
            AgentType,
            AgentTypeSopBinding,
        )

        agent_type = (
            await session.execute(
                select(AgentType).where(
                    AgentType.name == ASSISTANT_AGENT_TYPE_NAME,
                    AgentType.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if agent_type is None:
            agent_type = AgentType(
                tenant_id=tenant_id,
                name=ASSISTANT_AGENT_TYPE_NAME,
                description=(
                    "System-provided conversational assistant for Control "
                    "Center management across the Agents, Integrations, "
                    "System and Tenant Admin families."
                ),
                system_instruction=ASSISTANT_SYSTEM_INSTRUCTION,
                input_type=AgentInputType.conversation,
                output_type=AgentOutputType.auto,
                is_active=True,
                is_system=True,
                guardrail_max_iterations=ASSISTANT_GUARDRAIL_MAX_ITERATIONS,
            )
            session.add(agent_type)
            await session.flush()
            action = "created"
            logger.info(
                "AssistantSeeder: created assistant agent type '%s'",
                ASSISTANT_AGENT_TYPE_NAME,
            )
        else:
            action = "exists"
            updated = False
            if not agent_type.is_system:
                agent_type.is_system = True
                updated = True
            if agent_type.input_type != AgentInputType.conversation:
                agent_type.input_type = AgentInputType.conversation
                updated = True
            if agent_type.description != (
                "System-provided conversational assistant for Control "
                "Center management across the Agents, Integrations, "
                "System and Tenant Admin families."
            ):
                agent_type.description = (
                    "System-provided conversational assistant for Control "
                    "Center management across the Agents, Integrations, "
                    "System and Tenant Admin families."
                )
                updated = True
            if agent_type.system_instruction != ASSISTANT_SYSTEM_INSTRUCTION:
                agent_type.system_instruction = ASSISTANT_SYSTEM_INSTRUCTION
                updated = True
            if agent_type.role_id != role_id:
                agent_type.role_id = role_id
                updated = True
            if agent_type.identity_id != identity_id:
                agent_type.identity_id = identity_id
                updated = True
            if not agent_type.is_active:
                agent_type.is_active = True
                updated = True
            if agent_type.guardrail_max_iterations != ASSISTANT_GUARDRAIL_MAX_ITERATIONS:
                agent_type.guardrail_max_iterations = ASSISTANT_GUARDRAIL_MAX_ITERATIONS
                updated = True
            if updated:
                logger.info(
                    "AssistantSeeder: updated assistant agent type '%s'",
                    ASSISTANT_AGENT_TYPE_NAME,
                )

        # Direct association (visibility): the agent type is ASSIGNED the
        # routing SOP — its topology and context derive from this binding;
        # the role grant is the permission side only.
        if sop_id is not None:
            binding = (
                await session.execute(
                    select(AgentTypeSopBinding).where(
                        AgentTypeSopBinding.agent_type_id == agent_type.id,
                        AgentTypeSopBinding.sop_id == sop_id,
                    )
                )
            ).scalar_one_or_none()
            if binding is None:
                session.add(
                    AgentTypeSopBinding(
                        agent_type_id=agent_type.id,
                        sop_id=sop_id,
                        order=0,
                    )
                )
                await session.flush()
                logger.info(
                    "AssistantSeeder: assigned routing SOP to assistant '%s'",
                    ASSISTANT_AGENT_TYPE_NAME,
                )

        return action

    # ── Legacy cleanup ───────────────────────────────────────────────────────

    async def _retire_legacy_management_skill(
        self, session: AsyncSession, tenant_id: Any
    ) -> None:
        """Delete the pre-split single management skill + its 114 bindings.

        The monolithic ``control-center-management`` SKILL is superseded by
        the routing SOP + module skills.  Deleting the row cascades its
        ``SkillToolBinding``, ``AgentTypeSkillBinding`` and ``AgentRoleSkill``
        references.  Idempotent: once gone, nothing matches.
        """
        from app.db.models.skills import Skill

        legacy = (
            await session.execute(
                select(Skill).where(
                    Skill.name == LEGACY_MANAGEMENT_SKILL_NAME,
                    Skill.tenant_id == tenant_id,
                    Skill.is_system.is_(True),
                )
            )
        ).scalar_one_or_none()
        if legacy is None:
            return
        await session.delete(legacy)
        await session.flush()
        logger.info(
            "AssistantSeeder: retired legacy management skill '%s' for "
            "tenant %s", LEGACY_MANAGEMENT_SKILL_NAME, tenant_id,
        )

    async def _retire_legacy_management_rows(
        self, session: AsyncSession, tenant_id: Any
    ) -> None:
        """Delete legacy ``system____<bare>`` management rows + their bindings.

        Migration (FIX-20261101-000319): before the ``cc____`` namespace,
        management + meta tools were provisioned as ``system____<bare>``
        rows.  Those rows must no longer be grantable or listed.  This
        removes every management/meta McpTool row of the tenant whose
        canonical name still carries the ``system____`` prefix, together
        with any ``SkillToolBinding`` rows referencing them.  Idempotent.
        """
        from app.db.models.mcp_hub import McpTool
        from app.db.models.skills import SkillToolBinding
        from app.services.agents.system_tool_registry import SystemToolRegistry

        seeded_names = {e["original_name"] for e in SystemToolRegistry.get_cc_mcp_hub_entries()}
        legacy_rows = (
            (
                await session.execute(
                    select(McpTool).where(
                        McpTool.tenant_id == tenant_id,
                        McpTool.name.like(f"system{TOOL_SEPARATOR}%"),
                        McpTool.original_name.in_(seeded_names),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not legacy_rows:
            return

        legacy_ids = [row.id for row in legacy_rows]
        await session.execute(
            sqlalchemy_delete(SkillToolBinding).where(
                SkillToolBinding.tool_id.in_(legacy_ids)
            )
        )
        for row in legacy_rows:
            await session.delete(row)
        await session.flush()
        logger.info(
            "AssistantSeeder: retired %d legacy system____ management rows "
            "for tenant %s",
            len(legacy_rows), tenant_id,
        )

    # ── Management tool rows (cc____ mirrors) ────────────────────────────────

    async def _ensure_management_tool_rows(
        self, session: AsyncSession, tenant_id: Any
    ) -> None:
        """Upsert the tenant's own ``McpTool`` rows for the management tools.

        Idempotent and tenant-scoped: row id is a deterministic uuid5 of the
        registry entry's stable ``mcp_hub_id`` plus the tenant id.  The parent
        is the per-tenant "Control Center" MCP server (slug ``cc``).
        """
        from app.db.models.mcp_hub import McpServer, McpServerStatus, McpTool
        from app.services.agents.system_tool_registry import SystemToolRegistry

        await self._retire_legacy_management_rows(session, tenant_id)

        entries = SystemToolRegistry.get_cc_mcp_hub_entries()
        # The general meta tools (human_intervene) stay utility____-named but
        # still need a per-tenant row so management dispatch can resolve them.
        general_meta = {
            e["original_name"]: e
            for e in SystemToolRegistry.get_mcp_hub_entries()
            if e["original_name"] in SystemToolRegistry.get_meta_tool_names()
        }
        for name, entry in general_meta.items():
            if all(e["original_name"] != name for e in entries):
                entries.append(entry)
        if not entries:
            return

        existing_tools = (
            (
                await session.execute(
                    select(McpTool).where(
                        McpTool.tenant_id == tenant_id,
                        McpTool.original_name.in_(
                            {e["original_name"] for e in entries}
                        ),
                        McpTool.name.like(f"{CC_SERVER_SLUG}{TOOL_SEPARATOR}%"),
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_by_name = {t.original_name: t for t in existing_tools}

        missing = [e for e in entries if e["original_name"] not in existing_by_name]
        if not missing:
            return

        # Parent server: per-tenant "Control Center" entity (slug ``cc``).
        server_id = _tenant_cc_server_id(tenant_id)
        server = await session.get(McpServer, server_id)
        if server is None:
            session.add(
                McpServer(
                    id=server_id,
                    tenant_id=tenant_id,
                    name="Control Center",
                    slug="cc",
                    description=(
                        "Control Center management capabilities — the "
                        "cc____ management and meta tools, grantable to "
                        "roles per tool"
                    ),
                    base_url="",
                    status=McpServerStatus.active,
                    builtin_kind=BuiltinKind.control_center,
                )
            )
            await session.flush()
            logger.info(
                "AssistantSeeder: provisioned per-tenant Control Center "
                "(cc) server for tenant %s",
                tenant_id,
            )
        else:
            # FIX-20261101-090438: the cc entity is system-managed — the
            # seeder is its ONLY writer.  Refresh drifted fields on every
            # run (idempotent).
            canonical_description = (
                "Control Center management capabilities — the "
                "cc____ management and meta tools, grantable to "
                "roles per tool"
            )
            if (
                server.name != "Control Center"
                or server.description != canonical_description
                or server.base_url != ""
                or server.status != McpServerStatus.active
                or server.builtin_kind != BuiltinKind.control_center
            ):
                server.name = "Control Center"
                server.description = canonical_description
                server.base_url = ""
                server.status = McpServerStatus.active
                server.builtin_kind = BuiltinKind.control_center
                await session.flush()
                logger.info(
                    "AssistantSeeder: refreshed drifted Control Center "
                    "(cc) server for tenant %s",
                    tenant_id,
                )

        for entry in missing:
            tool_id = _tenant_management_tool_id(entry["id"], tenant_id)
            if await session.get(McpTool, tool_id) is not None:
                continue
            session.add(
                McpTool(
                    id=tool_id,
                    tenant_id=tenant_id,
                    server_id=server_id,
                    name=entry["name"],
                    original_name=entry["original_name"],
                    description=entry["description"],
                    input_schema=entry["input_schema"],
                    is_active=True,
                )
            )
            logger.info(
                "AssistantSeeder: provisioned management tool '%s' for "
                "tenant %s",
                entry["name"], tenant_id,
            )
        await session.flush()
