"""Pydantic v2 schemas for Agent Type SOP/Skill bindings."""
import uuid
from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.db.models.mcp_hub import CredentialRequirement

#: Frontend route where a tenant connects its own identity provider — the
#: remedy named by a credential-requirement refusal.
PROVIDER_CONFIG_ROUTE = "/system/identity-providers"


class SopBindingCreate(BaseModel):
    """Request schema for creating a new SOP binding entry."""

    sop_id: uuid.UUID
    order: int


class SkillBindingCreate(BaseModel):
    """Request schema for creating a new Skill binding entry."""

    skill_id: uuid.UUID
    order: int


class BindingResourceType(str, Enum):
    """Resource kind a binding error refers to."""

    ROLE = "role"
    SOP = "sop"
    SKILL = "skill"
    MCP_SERVER = "mcp_server"


class BindingRule(str, Enum):
    """Validation rule that produced a binding error."""

    ROLE_REQUIRED = "role_required"
    ROLE_ACCESS = "role_access"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"
    CREDENTIAL_REQUIREMENT = "credential_requirement"


class BindingError(BaseModel):
    """One structured binding-validation/conflict failure.

    ``message`` is the human-readable sentence (also exposed in the
    ``messages`` list for backwards compatibility); the other fields let the
    UI pinpoint exactly which role/skill/SOP failed and why.
    """

    resource_type: BindingResourceType
    resource_id: uuid.UUID | None = None
    rule: BindingRule
    message: str


class BindingValidationFailureDetail(BaseModel):
    """422 response detail shape when binding validation fails."""

    error: Literal["binding_validation_failed"]
    messages: list[str]
    errors: list[BindingError]


class BindingConflictFailureDetail(BaseModel):
    """409 response detail shape when a binding write hits a unique constraint."""

    error: Literal["binding_conflict"]
    messages: list[str]
    errors: list[BindingError]


class CredentialRequirementServer(BaseModel):
    """One MCP server that requires per-identity credentials.

    Exposed on the agent-type read model so the management UI can warn before
    saving that a built-in identity cannot satisfy this server.
    """

    server_id: uuid.UUID
    server_name: str
    server_slug: str | None = None
    requirement: CredentialRequirement = CredentialRequirement.per_identity
    #: Bound tool names that reach this server where known (empty for a
    #: server reached only through a role MCP session).
    tools: list[str] = []


class CredentialRequirementBindingError(BindingError):
    """A structured binding error for a per-identity credential conflict.

    Extends the existing :class:`BindingError` shape (so generic binding-error
    handling keeps working) with the server, requirement and affected tools.
    """

    resource_type: BindingResourceType = BindingResourceType.MCP_SERVER
    rule: BindingRule = BindingRule.CREDENTIAL_REQUIREMENT
    server_id: uuid.UUID
    server_name: str
    server_slug: str | None = None
    requirement: CredentialRequirement = CredentialRequirement.per_identity
    tools: list[str] = []


class CredentialRequirementFailureDetail(BaseModel):
    """422 response detail shape for a per-identity credential conflict.

    Returned by agent-type create/update (REST and the management/assistant
    path) when a built-in identity is bound to a server whose effective
    credential requirement is ``per_identity``. ``provider_route`` names the
    UI remedy (connect the tenant's own identity provider).
    """

    error: Literal["credential_requirement_failed"]
    message: str
    identity_id: uuid.UUID | None = None
    errors: list[CredentialRequirementBindingError]
    provider_route: str = PROVIDER_CONFIG_ROUTE


class DeprovisionedIdentityFailureDetail(BaseModel):
    """422 response detail shape when an agent type selects a retired identity."""

    error: Literal["identity_deprovisioned"]
    message: str
    identity_id: uuid.UUID


class SopBindingResponse(BaseModel):
    """Response schema for an SOP binding entry with denormalized SOP name."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sop_id: uuid.UUID
    sop_name: str
    order: int
    created_at: datetime


class SkillBindingResponse(BaseModel):
    """Response schema for a Skill binding entry with denormalized skill name."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    skill_id: uuid.UUID
    skill_name: str
    order: int
    created_at: datetime
