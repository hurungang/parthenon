"""BindingValidationService — validates SOP/Skill bindings against role permissions.

Also owns the *save-time* credential-requirement boundary: a ``built_in``
identity carries no credentials, so it can never be bound to a server whose
effective credential requirement is ``per_identity`` (OAuth2 / passthrough).
The compatibility decision is resolved from configuration only — never
inferred at run time — and is enforced here so both the REST write path and
the Control Center Assistant management path share one implementation.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agents import (
    AgentIdentity,
    AgentIdentityKind,
    AgentIdentityStatus,
    AgentRoleMcpSession,
    AgentRoleSOP,
    AgentRoleSkill,
    AgentType,
)
from app.db.models.mcp_hub import (
    CredentialRequirement,
    McpServer,
    McpSession,
    McpTool,
)
from app.db.models.skills import SkillToolBinding
from app.schemas.agent_type_bindings import (
    PROVIDER_CONFIG_ROUTE,
    BindingError,
    BindingResourceType,
    BindingRule,
    CredentialRequirementBindingError,
    CredentialRequirementFailureDetail,
    CredentialRequirementServer,
    DeprovisionedIdentityFailureDetail,
    SopBindingCreate,
    SkillBindingCreate,
)
from app.services.token_health import is_token_bearing_identity

logger = logging.getLogger(__name__)


async def validate_bindings(
    db: AsyncSession,
    role_id: uuid.UUID,
    sop_bindings: list[SopBindingCreate],
    skill_bindings: list[SkillBindingCreate],
) -> list[BindingError]:
    """Validate binding entries against the role's permitted SOPs and skills.

    Checks:
    1. Each bound SOP is accessible through the role.
    2. Each bound skill is accessible through the role.
    3. No duplicate SOP entries.
    4. No duplicate skill entries.

    Returns:
        A list of structured binding errors (empty list = valid). Each error
        carries the failing resource (type + id), the rule that failed, and a
        human-readable message.
    """
    errors: list[BindingError] = []

    if not role_id:
        if sop_bindings or skill_bindings:
            errors.append(
                BindingError(
                    resource_type=BindingResourceType.ROLE,
                    resource_id=None,
                    rule=BindingRule.ROLE_REQUIRED,
                    message=(
                        "Cannot set bindings without assigning a role to the agent type."
                    ),
                )
            )
        return errors

    # Query the role's permitted SOP IDs
    sop_result = await db.execute(
        select(AgentRoleSOP.sop_id).where(AgentRoleSOP.role_id == role_id)
    )
    permitted_sop_ids: set[uuid.UUID] = {row[0] for row in sop_result.fetchall()}

    # Query the role's permitted skill IDs
    skill_result = await db.execute(
        select(AgentRoleSkill.skill_id).where(AgentRoleSkill.role_id == role_id)
    )
    permitted_skill_ids: set[uuid.UUID] = {row[0] for row in skill_result.fetchall()}

    # Check SOP bindings
    seen_sop_ids: set[uuid.UUID] = set()
    for binding in sop_bindings:
        if binding.sop_id in seen_sop_ids:
            errors.append(
                BindingError(
                    resource_type=BindingResourceType.SOP,
                    resource_id=binding.sop_id,
                    rule=BindingRule.DUPLICATE,
                    message=(
                        f"Duplicate SOP binding: sop_id={binding.sop_id} appears more than once."
                    ),
                )
            )
        seen_sop_ids.add(binding.sop_id)

        if binding.sop_id not in permitted_sop_ids:
            errors.append(
                BindingError(
                    resource_type=BindingResourceType.SOP,
                    resource_id=binding.sop_id,
                    rule=BindingRule.ROLE_ACCESS,
                    message=(
                        f"SOP {binding.sop_id} is not accessible through the assigned role."
                    ),
                )
            )

    # Check Skill bindings
    seen_skill_ids: set[uuid.UUID] = set()
    for binding in skill_bindings:
        if binding.skill_id in seen_skill_ids:
            errors.append(
                BindingError(
                    resource_type=BindingResourceType.SKILL,
                    resource_id=binding.skill_id,
                    rule=BindingRule.DUPLICATE,
                    message=(
                        f"Duplicate Skill binding: skill_id={binding.skill_id} appears more than once."
                    ),
                )
            )
        seen_skill_ids.add(binding.skill_id)

        if binding.skill_id not in permitted_skill_ids:
            errors.append(
                BindingError(
                    resource_type=BindingResourceType.SKILL,
                    resource_id=binding.skill_id,
                    rule=BindingRule.ROLE_ACCESS,
                    message=(
                        f"Skill {binding.skill_id} is not accessible through the assigned role."
                    ),
                )
            )

    if errors:
        # Log every individual failure — a bare count hides which binding and
        # which rule failed, making support triage impossible.
        for error in errors:
            logger.warning(
                "Binding validation error for role_id=%s: resource_type=%s resource_id=%s rule=%s: %s",
                role_id,
                error.resource_type.value,
                error.resource_id,
                error.rule.value,
                error.message,
            )
        logger.warning(
            "Binding validation failed for role_id=%s: %d error(s)",
            role_id,
            len(errors),
        )

    return errors


# ── Credential-requirement boundary (save-time, configuration only) ───────────


class AgentTypeBindingSpec(NamedTuple):
    """The configuration that determines a candidate agent type's servers."""

    agent_type_id: uuid.UUID
    identity_id: uuid.UUID | None
    role_id: uuid.UUID | None
    skill_ids: tuple[uuid.UUID, ...]


class AgentTypeCredentialView(NamedTuple):
    """Resolved identity kind/status and per-identity servers for one agent type."""

    identity_kind: AgentIdentityKind | None
    identity_status: AgentIdentityStatus | None
    per_identity_servers: list[CredentialRequirementServer]


async def resolve_agent_type_credential_views(
    db: AsyncSession,
    specs: Sequence[AgentTypeBindingSpec],
) -> dict[uuid.UUID, AgentTypeCredentialView]:
    """Resolve, in bulk, which bound servers require per-identity credentials.

    A server requires per-identity credentials when:
    - a role MCP session pointing at it declares ``per_identity``; or
    - a tool reached through a bound skill declares
      ``requires_per_identity_credentials=True``, or leaves the override null
      and the server's session **for that role** is ``per_identity`` (when no
      role is supplied, the server's own effective requirement is used).

    Fixed number of queries regardless of the number of agent types (no N+1).
    """
    spec_list = list(specs)
    if not spec_list:
        return {}

    identity_ids = {s.identity_id for s in spec_list if s.identity_id is not None}
    role_ids = {s.role_id for s in spec_list if s.role_id is not None}
    all_skill_ids: set[uuid.UUID] = set()
    for spec in spec_list:
        all_skill_ids.update(spec.skill_ids)

    identities: dict[uuid.UUID, AgentIdentity] = {}
    if identity_ids:
        result = await db.execute(
            select(AgentIdentity).where(AgentIdentity.id.in_(identity_ids))
        )
        identities = {row.id: row for row in result.scalars().all()}

    # role_id -> server ids reached through a per-identity session
    role_server_ids: dict[uuid.UUID, set[uuid.UUID]] = {}
    if role_ids:
        result = await db.execute(
            select(
                AgentRoleMcpSession.role_id,
                McpSession.server_id,
                McpSession.credential_requirement,
            )
            .join(McpSession, McpSession.id == AgentRoleMcpSession.mcp_session_id)
            .where(AgentRoleMcpSession.role_id.in_(role_ids))
        )
        for role_id, server_id, requirement in result.all():
            if requirement == CredentialRequirement.per_identity:
                role_server_ids.setdefault(role_id, set()).add(server_id)

    # skill_id -> tool ids reached through the bound skill
    skill_tool_ids: dict[uuid.UUID, list[uuid.UUID]] = {}
    if all_skill_ids:
        result = await db.execute(
            select(SkillToolBinding.skill_id, SkillToolBinding.tool_id).where(
                SkillToolBinding.skill_id.in_(all_skill_ids)
            )
        )
        for skill_id, tool_id in result.all():
            skill_tool_ids.setdefault(skill_id, []).append(tool_id)

    all_tool_ids = {tid for tids in skill_tool_ids.values() for tid in tids}
    tools: dict[uuid.UUID, McpTool] = {}
    if all_tool_ids:
        result = await db.execute(select(McpTool).where(McpTool.id.in_(all_tool_ids)))
        tools = {tool.id: tool for tool in result.scalars().all()}

    server_ids: set[uuid.UUID] = set()
    for server_ids_for_role in role_server_ids.values():
        server_ids |= server_ids_for_role
    server_ids |= {tool.server_id for tool in tools.values()}

    servers: dict[uuid.UUID, McpServer] = {}
    if server_ids:
        result = await db.execute(select(McpServer).where(McpServer.id.in_(server_ids)))
        servers = {server.id: server for server in result.scalars().all()}

    # A server's own effective requirement, inherited by tools with no override.
    server_requires_per_identity: set[uuid.UUID] = set()
    if server_ids:
        result = await db.execute(
            select(McpSession.server_id, McpSession.credential_requirement).where(
                McpSession.server_id.in_(server_ids)
            )
        )
        for server_id, requirement in result.all():
            if requirement == CredentialRequirement.per_identity:
                server_requires_per_identity.add(server_id)

    views: dict[uuid.UUID, AgentTypeCredentialView] = {}
    for spec in spec_list:
        per_server_tools: dict[uuid.UUID, set[str]] = {}
        if spec.role_id is not None:
            for server_id in role_server_ids.get(spec.role_id, set()):
                per_server_tools.setdefault(server_id, set())

        for skill_id in spec.skill_ids:
            for tool_id in skill_tool_ids.get(skill_id, []):
                tool = tools.get(tool_id)
                if tool is None:
                    continue  # virtual tool — no MCP server to evaluate
                override = tool.requires_per_identity_credentials
                if override is True:
                    requires = True
                elif override is False:
                    requires = False
                elif spec.role_id is not None:
                    # Inherit from the session this role actually uses for the
                    # server — not from an unrelated role's session.
                    requires = tool.server_id in role_server_ids.get(
                        spec.role_id, set()
                    )
                else:
                    requires = tool.server_id in server_requires_per_identity
                if requires:
                    per_server_tools.setdefault(tool.server_id, set()).add(tool.name)

        per_identity_servers: list[CredentialRequirementServer] = []
        for server_id, tool_names in per_server_tools.items():
            server = servers.get(server_id)
            if server is None:
                continue
            per_identity_servers.append(
                CredentialRequirementServer(
                    server_id=server.id,
                    server_name=server.name,
                    server_slug=server.slug,
                    requirement=CredentialRequirement.per_identity,
                    tools=sorted(tool_names),
                )
            )
        per_identity_servers.sort(key=lambda item: item.server_name)

        identity = identities.get(spec.identity_id) if spec.identity_id else None
        views[spec.agent_type_id] = AgentTypeCredentialView(
            identity_kind=identity.identity_kind if identity is not None else None,
            identity_status=identity.status if identity is not None else None,
            per_identity_servers=per_identity_servers,
        )
    return views


async def resolve_per_identity_servers(
    db: AsyncSession,
    *,
    role_id: uuid.UUID | None,
    skill_ids: Sequence[uuid.UUID],
) -> list[CredentialRequirementServer]:
    """The servers requiring per-identity credentials for a candidate binding."""
    sentinel = uuid.uuid4()
    views = await resolve_agent_type_credential_views(
        db,
        [AgentTypeBindingSpec(sentinel, None, role_id, tuple(skill_ids))],
    )
    return views[sentinel].per_identity_servers


async def resolve_credential_requirement_violations(
    db: AsyncSession,
    *,
    identity_id: uuid.UUID | None,
    role_id: uuid.UUID | None,
    skill_ids: Sequence[uuid.UUID],
) -> list[BindingError]:
    """Resolve per-identity credential conflicts for a candidate binding.

    Returns the existing structured ``BindingError`` shape (with the
    ``credential_requirement`` rule) — never raises. A provider-backed identity
    (or no identity) never yields a violation; a role whose servers are all
    ``platform_held``/``none`` yields none either.
    """
    if identity_id is None:
        return []
    identity = await db.get(AgentIdentity, identity_id)
    if identity is None or is_token_bearing_identity(identity):
        return []

    servers = await resolve_per_identity_servers(
        db, role_id=role_id, skill_ids=skill_ids
    )
    return [
        CredentialRequirementBindingError(
            resource_type=BindingResourceType.MCP_SERVER,
            resource_id=server.server_id,
            rule=BindingRule.CREDENTIAL_REQUIREMENT,
            server_id=server.server_id,
            server_name=server.server_name,
            server_slug=server.server_slug,
            requirement=server.requirement,
            tools=list(server.tools),
            message=(
                f"MCP server '{server.server_name}' requires per-identity "
                f"credentials ({server.requirement.value})"
                + (
                    f" for tool(s): {', '.join(server.tools)}"
                    if server.tools
                    else ""
                )
                + ". A built-in identity has no credentials. Select a "
                "provider-backed identity, remove this server from the "
                "role/skill bindings, or connect your own identity provider "
                f"({PROVIDER_CONFIG_ROUTE})."
            ),
        )
        for server in servers
    ]


def build_credential_requirement_failure(
    errors: Sequence[BindingError],
    *,
    identity_id: uuid.UUID | None,
) -> CredentialRequirementFailureDetail:
    """Build the dedicated 422 detail from resolved violations."""
    structured = [
        error
        for error in errors
        if isinstance(error, CredentialRequirementBindingError)
    ]
    names = sorted({error.server_name for error in structured})
    return CredentialRequirementFailureDetail(
        error="credential_requirement_failed",
        message=(
            "This agent type cannot use a built-in identity: bound server(s) "
            + ", ".join(f"'{name}'" for name in names)
            + " require per-identity credentials."
        ),
        identity_id=identity_id,
        errors=structured,
    )


async def resolve_deprovisioned_identity(
    db: AsyncSession,
    identity_id: uuid.UUID | None,
) -> DeprovisionedIdentityFailureDetail | None:
    """Return a refusal detail when *identity_id* selects a retired identity."""
    if identity_id is None:
        return None
    identity = await db.get(AgentIdentity, identity_id)
    if identity is None or identity.status != AgentIdentityStatus.deprovisioned:
        return None
    return DeprovisionedIdentityFailureDetail(
        error="identity_deprovisioned",
        message=(
            f"Agent identity '{identity.name}' is deprovisioned and can no "
            "longer be bound to an agent type. Re-point this agent type to an "
            "active identity."
        ),
        identity_id=identity.id,
    )


async def enforce_agent_type_binding_guard(
    db: AsyncSession,
    *,
    identity_id: uuid.UUID | None,
    role_id: uuid.UUID | None,
    skill_ids: Sequence[uuid.UUID],
    check_retired: bool = True,
) -> None:
    """Shared save-time guard for agent-type identity bindings.

    Raises ``HTTPException`` 422 with the dedicated detail shape. Used by the
    REST create/update endpoints and the Control Center Assistant management
    path so both share one implementation.
    """
    from fastapi import HTTPException, status

    if check_retired:
        deprovisioned = await resolve_deprovisioned_identity(db, identity_id)
        if deprovisioned is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=deprovisioned.model_dump(mode="json"),
            )

    violations = await resolve_credential_requirement_violations(
        db, identity_id=identity_id, role_id=role_id, skill_ids=skill_ids
    )
    if violations:
        detail = build_credential_requirement_failure(
            violations, identity_id=identity_id
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=detail.model_dump(mode="json"),
        )


async def populate_agent_type_credential_views(
    db: AsyncSession,
    agent_types: Sequence[AgentType],
    reads: Sequence[Any],
) -> None:
    """Populate ``identity_kind``/``identity_status`` and per-identity servers.

    Used by the agent-type read endpoints so one GET is enough for the form to
    warn about incompatible servers (no extra endpoint).
    """
    from sqlalchemy import inspect as sa_inspect

    specs: list[AgentTypeBindingSpec] = []
    for agent_type in agent_types:
        skill_ids: tuple[uuid.UUID, ...] = ()
        try:
            if "skill_bindings" not in sa_inspect(agent_type).unloaded:
                skill_ids = tuple(
                    binding.skill_id for binding in agent_type.skill_bindings
                )
        except Exception:  # noqa: BLE001 — read view is advisory
            skill_ids = ()
        specs.append(
            AgentTypeBindingSpec(
                agent_type_id=agent_type.id,
                identity_id=agent_type.identity_id,
                role_id=agent_type.role_id,
                skill_ids=skill_ids,
            )
        )

    views = await resolve_agent_type_credential_views(db, specs)
    for read in reads:
        view = views.get(read.id)
        if view is None:
            continue
        read.identity_kind = view.identity_kind
        read.identity_status = view.identity_status
        read.per_identity_credential_servers = view.per_identity_servers
