"""Skill dispatcher endpoints — skill-scoped lazy tool loading (Phase 9).

Implements the operator amendment to ``unified-agent-io-contract``: skill
instructions and skill-bound tool schemas are NO LONGER preloaded into the
agent context. The context carries only skill summaries plus two stable
dispatcher tools (``load_skill`` / ``use_skill_tool``, registered in
``SystemToolRegistry``). Communication Hub routes those tools to this
router via the registry endpoint map (same path as every other system
tool), so Agent Runtime needs no new dispatch machinery.

Routes (all under /internal/skills, service-certificate + tenant context):
  POST /load         — full instructions + bound tool schemas for one skill

The permission check here IS the structural visibility rule: a skill is
loadable only when it is bound to the agent type, granted to the agent's
role, referenced by a bound SOP's ``skill_invocation`` steps, or inherent
(``self-context`` / ``workflow-optimization`` — available to every agent).
A tool is invocable only through its owning loaded skill. There is NO
name-based filtering anywhere.
"""
from __future__ import annotations

import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import require_internal_tenant_context, require_service_certificate
from app.db.session import DbSession
from app.services.agents.builtin_skills import (
    get_inherent_skill_definition,
    get_inherent_skill_tool_schemas,
)
from app.services.agents.system_tool_registry import SystemToolRegistry
from app.services.validation.mcp_input_validator import validate_mcp_tool_input

logger = logging.getLogger(__name__)

SkillsDispatchRouter = APIRouter(
    prefix="/internal/skills",
    tags=["internal"],
    dependencies=[
        Depends(require_service_certificate),
        Depends(require_internal_tenant_context),
    ],
)


class SkillDispatchRequest(BaseModel):
    """Request body — same shape CH's system-tool routing forwards."""

    session_id: str
    agent_type_id: str | None = None
    conversation_session_id: str | None = None
    tool_args: dict[str, Any]


class SkillToolDescriptor(BaseModel):
    """One bound tool of a loaded skill (full schema appendix)."""

    name: str
    description: str | None = None
    input_schema: dict[str, Any] | None = None


class SkillLoadResult(BaseModel):
    name: str
    description: str | None = None
    instructions: str | None = None
    tools: list[SkillToolDescriptor]


class SkillLoadResponse(BaseModel):
    """``{"result": ...}`` envelope — identical to system-tool responses."""

    result: SkillLoadResult


# ── Self-call transport (mirrors CH's `_build_control_center_auth`) ─────────


def _allow_insecure_internal_fallback() -> bool:
    environment = os.environ.get("ENVIRONMENT", "").strip().lower()
    opt_in = os.environ.get("ALLOW_INSECURE_INTERNAL_CALL_FALLBACK", "").strip().lower()
    return environment == "development" and opt_in in {"1", "true", "yes", "on"}


def _build_self_auth(request: Request, cc_base: str) -> tuple[dict[str, Any], dict[str, str]]:
    """Build transport kwargs/headers for CC → CC internal calls.

    CC carries its OWN service certificate (settings-based:
    ``certs/control-center/service-cert.pem`` via ``CC_CERT_PATH``) — the same
    one ``ControlCenterCommHubClient`` presents to CH. ``app.state`` is NOT
    consulted: CC does not run an AR-style CertificateManager.
    """
    import os
    from pathlib import Path

    from app.core.ssl_context import get_ssl_context

    client_kwargs: dict[str, Any] = {"timeout": 120.0, "verify": get_ssl_context()}
    headers: dict[str, str] = {}

    cert_path = os.environ.get(
        "CC_CERT_PATH", "certs/control-center/service-cert.pem"
    )
    key_path = os.environ.get(
        "CC_KEY_PATH", "certs/control-center/service-key.pem"
    )
    if Path(cert_path).exists() and Path(key_path).exists():
        if cc_base.startswith("https://"):
            client_kwargs["cert"] = (cert_path, key_path)
        else:
            cert_content = Path(cert_path).read_text()
            headers["X-Client-Certificate"] = cert_content.replace(chr(10), chr(92) + "n")

        return client_kwargs, headers

    if _allow_insecure_internal_fallback():
        logger.warning(
            "Skill dispatcher using insecure internal-call fallback (development opt-in)"
        )
        return client_kwargs, headers

    raise HTTPException(
        status_code=503,
        detail="Control Center service certificate is required for skill dispatcher self-calls",
    )


async def _cc_self_post(request: Request, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """POST to a CC internal endpoint of THIS service and return the JSON body.

    HTTP 4xx (e.g. the MCP proxy's 422 input-validation rejection) is
    converted to an in-band ``{"error": ...}`` result so the model can
    correct its arguments and retry; 5xx raises 502.
    """
    from app.core.config import get_settings
    from app.core.internal_http import internal_httpx_client

    cc_base = get_settings().control_center_url or "http://localhost:8000"
    client_kwargs, headers = _build_self_auth(request, cc_base)
    async with internal_httpx_client(**client_kwargs) as client:
        response = await client.post(f"{cc_base}{path}", json=payload, headers=headers)

    if response.status_code >= 400:
        detail = response.text[:300]
        if response.status_code < 500:
            logger.warning(
                "Skill dispatcher self-call %s rejected: HTTP %s - %s",
                path, response.status_code, detail,
            )
            return {"error": f"HTTP {response.status_code} - {detail}"}
        raise HTTPException(
            status_code=502,
            detail=f"Control Center internal call failed: HTTP {response.status_code} - {detail}",
        )
    return response.json()


# ── Event logging (best-effort; agent sessions only) ────────────────────────


async def _log_skill_event(
    db: DbSession,
    session_id: str,
    event_type: str,
    message: str,
    data: dict[str, Any],
) -> None:
    """Persist ``skill_loaded`` / ``skill_tool_invoked`` execution events.

    Conversation sessions have no AgentJob-backed row — the FK violation is
    swallowed (same defence as the internal log endpoint).
    """
    try:
        from app.db.models.session_logs import (
            ExecutionActorType,
            ExecutionEventCategory,
            ExecutionLogEntry,
        )

        db.add(ExecutionLogEntry(
            id=uuid.uuid4(),
            session_id=uuid.UUID(session_id),
            event_type=event_type,
            log_level="INFO",
            message=message,
            data=data,
            event_category=ExecutionEventCategory.functional,
            actor_type=ExecutionActorType.system,
            timestamp=datetime.now(timezone.utc),
        ))
        await db.commit()
    except Exception as exc:  # never break the dispatch on logging
        logger.warning("Failed to log %s for session %s: %s", event_type, session_id, exc)
        try:
            await db.rollback()
        except Exception:
            pass


# ── Skill resolution & binding validation ───────────────────────────────────


async def _resolve_skill_for_agent(
    db: DbSession,
    skill_name: str,
    agent_type_id: str | None,
) -> dict[str, Any]:
    """Resolve a skill and validate it is bound to the requesting agent.

    Returns ``{"kind": "inherent", "definition": ...}`` or
    ``{"kind": "db", "skill": <Skill row>, "role_id": ...}``.
    Raises ``HTTPException(404)`` with an actionable message otherwise.
    """
    inherent = get_inherent_skill_definition(skill_name)
    if inherent is not None:
        # Inherent skills are available to EVERY agent (zero configuration).
        return {"kind": "inherent", "definition": inherent}

    if not agent_type_id:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Skill '{skill_name}' not found. Inherent skills "
                "(self-context, workflow-optimization) are always available; "
                "other skills require agent_type_id."
            ),
        )

    from sqlalchemy import select

    from app.db.models.agents import (
        AgentRoleSkill,
        AgentType,
        AgentTypeSkillBinding,
        AgentTypeSopBinding,
    )
    from app.db.models.skills import Skill, SopStep, SopStepType

    agent_type = await db.get(AgentType, uuid.UUID(agent_type_id))
    if agent_type is None:
        raise HTTPException(
            status_code=404,
            detail=f"Agent type {agent_type_id} not found",
        )

    skill_row = (
        await db.execute(select(Skill).where(Skill.name == skill_name))
    ).scalar_one_or_none()
    if skill_row is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Skill '{skill_name}' does not exist in this workspace. "
                "Load one of your listed skills by its exact name."
            ),
        )

    # Bound to the agent type?
    bound = (
        await db.execute(
            select(AgentTypeSkillBinding.id).where(
                AgentTypeSkillBinding.agent_type_id == agent_type.id,
                AgentTypeSkillBinding.skill_id == skill_row.id,
            )
        )
    ).scalar_one_or_none()
    if bound is not None:
        return {"kind": "db", "skill": skill_row, "role_id": agent_type.role_id}

    # Granted to the agent's role?
    if agent_type.role_id:
        granted = (
            await db.execute(
                select(AgentRoleSkill.id).where(
                    AgentRoleSkill.role_id == agent_type.role_id,
                    AgentRoleSkill.skill_id == skill_row.id,
                )
            )
        ).scalar_one_or_none()
        if granted is not None:
            return {"kind": "db", "skill": skill_row, "role_id": agent_type.role_id}

    # Referenced by a bound SOP's skill_invocation step?
    sop_rows = await db.execute(
        select(AgentTypeSopBinding.sop_id).where(
            AgentTypeSopBinding.agent_type_id == agent_type.id
        )
    )
    sop_ids = [row[0] for row in sop_rows.fetchall()]
    if sop_ids:
        step = (
            await db.execute(
                select(SopStep.id).where(
                    SopStep.sop_id.in_(sop_ids),
                    SopStep.step_type == SopStepType.skill_invocation,
                    SopStep.skill_id == skill_row.id,
                )
            ).scalar_one_or_none()
        )
        if step is not None:
            return {"kind": "db", "skill": skill_row, "role_id": agent_type.role_id}

    raise HTTPException(
        status_code=404,
        detail=(
            f"Skill '{skill_name}' is not bound to this agent. Ask your "
            "operator to bind it (agent-type skill binding or role grant) "
            "before it can be loaded."
        ),
    )


async def _db_skill_tool_descriptors(
    db: DbSession, skill_id: Any
) -> list[dict[str, Any]]:
    """Full descriptors of a DB skill's bound tools (SkillToolBinding → McpTool)."""
    from sqlalchemy import select

    from app.db.models.mcp_hub import McpTool
    from app.db.models.skills import SkillToolBinding

    rows = await db.execute(
        select(McpTool.name, McpTool.description, McpTool.input_schema)
        .join(SkillToolBinding, SkillToolBinding.tool_id == McpTool.id)
        .where(
            SkillToolBinding.skill_id == skill_id,
            McpTool.is_active.is_(True),
        )
        .order_by(SkillToolBinding.order)
    )
    return [
        {"name": name, "description": description, "input_schema": input_schema}
        for name, description, input_schema in rows.fetchall()
    ]


def _log_and_raise_404(detail: str) -> HTTPException:
    return HTTPException(status_code=404, detail=detail)


# ── Endpoints ────────────────────────────────────────────────────────────────


@SkillsDispatchRouter.post(
    "/load",
    response_model=SkillLoadResponse,
    dependencies=[Depends(require_service_certificate)],
    summary="Load a skill's full instructions and bound tool schemas",
)
async def load_skill(
    body: SkillDispatchRequest,
    request: Request,
    db: DbSession,
) -> SkillLoadResponse:
    """Return full instructions + the schemas of the skill's bound tools.

    The agent context preloads only skill summaries; the model calls
    ``load_skill`` (routed by Communication Hub through the registry map)
    to materialise a skill on demand.
    """
    skill_name = str((body.tool_args or {}).get("skill") or "").strip()
    if not skill_name:
        raise HTTPException(
            status_code=422,
            detail="Missing required argument 'skill'. Pass the skill name exactly as listed in your skills summary.",
        )

    resolved = await _resolve_skill_for_agent(db, skill_name, body.agent_type_id)

    if resolved["kind"] == "inherent":
        definition = resolved["definition"]
        result = SkillLoadResult(
            name=definition.name,
            description=definition.description,
            instructions=definition.instructions,
            tools=[
                SkillToolDescriptor(**descriptor)
                for descriptor in get_inherent_skill_tool_schemas(skill_name)
            ],
        )
    else:
        skill = resolved["skill"]
        result = SkillLoadResult(
            name=skill.name,
            description=skill.description,
            instructions=skill.instructions,
            tools=[
                SkillToolDescriptor(**descriptor)
                for descriptor in await _db_skill_tool_descriptors(db, skill.id)
            ],
        )

    await _log_skill_event(
        db,
        body.session_id,
        "skill_loaded",
        f"Skill '{skill_name}' loaded ({len(result.tools)} tool(s) bound)",
        {
            "skill": skill_name,
            "tool_count": len(result.tools),
            "agent_type_id": body.agent_type_id,
            "session_id": body.session_id,
        },
    )
    return SkillLoadResponse(result=result)


