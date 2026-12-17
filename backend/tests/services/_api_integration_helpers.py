"""Shared fixtures/helpers for API-integration backend tests.

Pure test-support module: builds tenants, integrations, sample OpenAPI
specifications and sessions against the test database session. Not collected
by pytest (leading underscore).
"""
from __future__ import annotations

import copy
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
)
from app.db.models.mcp_hub import McpServer, McpServerKind, McpSession, McpTool
from app.db.models.tenant import Tenant


def unique_slug(prefix: str = "apiint") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


async def make_tenant(db: AsyncSession, label: str = "apiint") -> Tenant:
    suffix = uuid.uuid4().hex[:10]
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Tenant {label} {suffix}",
        slug=f"{label}-{suffix}",
        is_system_tenant=False,
    )
    db.add(tenant)
    await db.flush()
    return tenant


SPEC_JSON: dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Widget API", "version": "1.0.0"},
    "servers": [{"url": "https://api.widgets.test/v1"}],
    "paths": {
        "/widgets/{widget_id}": {
            "get": {
                "operationId": "getWidget",
                "summary": "Get widget",
                "description": "Fetch one widget by id.",
                "parameters": [
                    {
                        "name": "widget_id",
                        "in": "path",
                        "required": True,
                        "description": "Widget identifier",
                        "schema": {"type": "string"},
                    },
                    {
                        "name": "verbose",
                        "in": "query",
                        "required": False,
                        "description": "Include extra detail",
                        "schema": {"type": "boolean"},
                    },
                    {
                        "name": "X-Trace-Id",
                        "in": "header",
                        "required": False,
                        "schema": {"type": "string"},
                    },
                    {
                        "name": "session_cookie",
                        "in": "cookie",
                        "required": False,
                        "schema": {"type": "string"},
                    },
                ],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string"},
                                        "name": {"type": "string"},
                                    },
                                }
                            }
                        },
                    }
                },
            },
            "delete": {
                "operationId": "deleteWidget",
                "summary": "Delete widget",
                "description": "Delete a widget permanently.",
                "parameters": [
                    {
                        "name": "widget_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "responses": {"204": {"description": "deleted"}},
            },
        },
        "/widgets": {
            "post": {
                "operationId": "createWidget",
                "summary": "Create widget",
                "description": "Create a new widget.",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {
                                    "name": {
                                        "type": "string",
                                        "description": "Widget name",
                                    },
                                    "size": {
                                        "type": "integer",
                                        "enum": [1, 2, 3],
                                        "description": "Widget size",
                                    },
                                    "tags": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                },
                            }
                        }
                    },
                },
                "responses": {
                    "201": {
                        "description": "created",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"id": {"type": "string"}},
                                }
                            }
                        },
                    }
                },
            }
        },
    },
}


def spec_copy() -> dict[str, Any]:
    return copy.deepcopy(SPEC_JSON)


def make_spec_v2() -> dict[str, Any]:
    """Upgrade spec relative to SPEC_JSON (active-v1 shape):
    - getWidget: modified (parameters + API description changed)
    - createWidget: unchanged
    - deleteWidget: removed
    - listWidgets: added
    """
    spec = spec_copy()
    get_op = spec["paths"]["/widgets/{widget_id}"]["get"]
    get_op["description"] = "Fetch one widget by id (v2)."
    get_op["parameters"].append(
        {
            "name": "expand",
            "in": "query",
            "required": False,
            "description": "Expand relations",
            "schema": {"type": "string"},
        }
    )
    del spec["paths"]["/widgets/{widget_id}"]["delete"]
    spec["paths"]["/widgets"]["get"] = {
        "operationId": "listWidgets",
        "summary": "List widgets",
        "description": "List widgets with optional paging.",
        "parameters": [
            {
                "name": "limit",
                "in": "query",
                "required": False,
                "schema": {"type": "integer"},
            }
        ],
        "responses": {
            "200": {
                "description": "ok",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "items": {"type": "array"}
                            },
                        }
                    }
                },
            }
        },
    }
    return spec


def make_spec_with_undescribed() -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {"title": "Undescribed API", "version": "1.0.0"},
        "servers": [{"url": "https://api.undescribed.test"}],
        "paths": {
            "/ping": {
                "get": {
                    "operationId": "ping",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }


def make_spec_no_operation_id() -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {"title": "No operationId API", "version": "1.0.0"},
        "servers": [{"url": "https://api.noids.test"}],
        "paths": {
            "/things/{thing_id}": {
                "get": {
                    "summary": "Get thing",
                    "description": "Fetch a thing",
                    "parameters": [
                        {
                            "name": "thing_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }


async def setup_integration(
    db: AsyncSession,
    tenant_id: uuid.UUID | None,
    *,
    slug: str | None = None,
    name: str | None = None,
    spec: dict[str, Any] | None = None,
    import_spec: bool = True,
    source_format: str | None = None,
    created_by_id: uuid.UUID | None = None,
):
    from app.services.api_integration.service import ApiIntegrationService

    service = ApiIntegrationService()
    slug = slug or unique_slug()
    server = await service.create_integration(
        db,
        tenant_id,
        name=name or f"Integration {slug}",
        slug=slug,
        description="test integration",
    )
    if import_spec:
        await service.import_initial_spec(
            db,
            tenant_id,
            server.id,
            content=copy.deepcopy(spec if spec is not None else SPEC_JSON),
            source_format=source_format,
            created_by_id=created_by_id,
        )
    return await service.require_integration(db, tenant_id, server.id)


async def reload_server(db: AsyncSession, tenant_id: uuid.UUID | None, server_id):
    from app.services.api_integration.service import ApiIntegrationService

    return await ApiIntegrationService().require_integration(db, tenant_id, server_id)


async def create_session(
    db: AsyncSession,
    server: McpServer,
    *,
    name: str = "default",
    auth_type: str = "none",
    credentials: dict[str, Any] | None = None,
    credential_config: dict[str, Any] | None = None,
    is_default: bool | None = None,
    is_active: bool = True,
) -> McpSession:
    from app.services.api_integration.sessions import ApiSessionService

    return await ApiSessionService().create_session(
        db,
        server,
        name=name,
        auth_type=auth_type,
        credentials=credentials,
        credential_config=credential_config,
        is_default=is_default,
        is_active=is_active,
    )


async def get_versions(db: AsyncSession, server: McpServer) -> list[ApiIntegrationVersion]:
    from app.services.api_integration.projector import load_profile
    from app.services.api_integration.versions import ApiIntegrationVersionService

    profile = await load_profile(db, server)
    return await ApiIntegrationVersionService()._load_versions(db, profile)


async def get_operations(db: AsyncSession, version_id: uuid.UUID) -> list[ApiOperation]:
    result = await db.execute(
        select(ApiOperation)
        .where(ApiOperation.api_integration_version_id == version_id)
        .order_by(ApiOperation.operation_key)
    )
    return list(result.scalars().all())


async def get_operation(
    db: AsyncSession, version_id: uuid.UUID, operation_key: str
) -> ApiOperation:
    result = await db.execute(
        select(ApiOperation).where(
            ApiOperation.api_integration_version_id == version_id,
            ApiOperation.operation_key == operation_key,
        )
    )
    return result.scalar_one()


async def get_tools(db: AsyncSession, server_id: uuid.UUID) -> list[McpTool]:
    result = await db.execute(
        select(McpTool)
        .where(McpTool.server_id == server_id)
        .order_by(McpTool.name)
    )
    return list(result.scalars().all())


async def select_all_operations(db: AsyncSession, version_id: uuid.UUID) -> None:
    for op in await get_operations(db, version_id):
        op.is_selected = True
    await db.flush()


async def prepare_activatable(
    db: AsyncSession,
    tenant_id: uuid.UUID | None,
    server: McpServer,
    *,
    session_name: str = "default",
    auth_type: str = "none",
    select_operations: tuple[str, ...] | None = None,
) -> tuple[ApiIntegrationVersion, McpSession]:
    """Select operations (all by default) + create a usable session."""
    from app.services.api_integration.projector import load_profile

    profile = await load_profile(db, server)
    versions = await get_versions(db, server)
    version = next((v for v in versions if v.id == profile.active_version_id), None)
    if version is None:
        version = max(versions, key=lambda v: v.version_number) if versions else None
    assert version is not None
    for op in await get_operations(db, version.id):
        if select_operations is None or op.operation_key in select_operations:
            op.is_selected = True
    await db.flush()
    session = await create_session(
        db,
        server,
        name=session_name,
        auth_type=auth_type,
        credentials=({"token": "test-token"} if auth_type == "bearer_token" else None),
    )
    return version, session


async def get_profile(db: AsyncSession, server: McpServer) -> ApiIntegrationProfile:
    result = await db.execute(
        select(ApiIntegrationProfile).where(
            ApiIntegrationProfile.tool_server_id == server.id
        )
    )
    return result.scalar_one()


def spec_with_second_server() -> dict[str, Any]:
    spec = spec_copy()
    spec["servers"] = [
        {"url": "https://api.widgets.test/v1"},
        {"url": "https://api.widgets.test/v2"},
    ]
    return spec
