"""Pydantic v2 schemas for API Integrations.

Covers integration CRUD, initial OpenAPI import, version list/compare/save/
detail/activation/discard, in-place operation curation, API sessions (API
auth subset with write-only credentials and configured indicators) and the
structured error payload. Secret fields are write-only and never serialized.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.db.models.api_integration import (
    ApiOperationSyncStatus,
    ApiSpecParseStatus,
    ApiSpecSourceFormat,
    ApiVersionStatus,
    HttpMethod,
)
from app.db.models.mcp_hub import CredentialRequirement, McpServerStatus

#: Allowed auth types for API integration sessions (API subset).
ApiSessionAuthType = Literal["api_key", "bearer_token", "basic_auth", "none"]
_ALLOWED_API_AUTH = frozenset({"api_key", "bearer_token", "basic_auth", "none"})

SLUG_PATTERN = r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$"

SlugStr = Annotated[
    str, StringConstraints(min_length=1, max_length=100, pattern=SLUG_PATTERN)
]
NameStr = Annotated[str, StringConstraints(min_length=1, max_length=200)]


def _validate_api_auth_type(value: Any) -> str:
    if value is None:
        return value
    text = str(value).strip().lower()
    if text not in _ALLOWED_API_AUTH:
        raise ValueError(
            f"Unsupported API session auth_type '{value}'. Allowed: "
            "api_key, bearer_token, basic_auth, none (oauth2 and passthrough are MCP-only)."
        )
    return text


# ── Structured error ─────────────────────────────────────────────────────────


class ApiStructuredProblem(BaseModel):
    """One field-level problem in a structured validation/conflict error."""

    code: str | None = None
    field: str | None = None
    problem: str
    remedy: str | None = None


class ApiStructuredError(BaseModel):
    """Machine-readable validation/conflict/prerequisite error payload."""

    error: str = "validation_failed"
    message: str | None = None
    problems: list[ApiStructuredProblem] = Field(default_factory=list)


# ── Operations & versions ────────────────────────────────────────────────────


class ApiOperationRead(BaseModel):
    """One version-scoped operation in the full catalogue."""

    id: uuid.UUID
    version_id: uuid.UUID
    operation_key: str
    operation_id: str | None = None
    method: HttpMethod
    path: str
    summary: str | None = None
    api_description: str | None = None
    curated_description: str | None = None
    effective_description: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    response_schema: dict[str, Any] | None = None
    tool_name: str
    is_selected: bool = False
    sync_status: ApiOperationSyncStatus = ApiOperationSyncStatus.pending
    availability: str = "unavailable"
    is_available: bool = False
    editable: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ApiIntegrationVersionSummary(BaseModel):
    """Version list/summary projection with traceability and counts."""

    id: uuid.UUID
    integration_id: uuid.UUID | None = None
    version_number: int
    status: ApiVersionStatus
    source_format: ApiSpecSourceFormat
    spec_title: str
    spec_version: str
    base_url: str
    source_url: str | None = None
    parse_status: ApiSpecParseStatus = ApiSpecParseStatus.valid
    parse_errors: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    content_hash: str | None = None
    base_version_id: uuid.UUID | None = None
    change_summary: dict[str, Any] | None = None
    created_by_id: uuid.UUID | None = None
    created_at: datetime | None = None
    activated_by_id: uuid.UUID | None = None
    activated_at: datetime | None = None
    catalogue_count: int = 0
    exposed_count: int = 0
    editable: bool = False
    is_active: bool = False


class ApiIntegrationVersionRead(ApiIntegrationVersionSummary):
    """Version read model (full snapshot metadata)."""


class ApiIntegrationVersionDetail(ApiIntegrationVersionRead):
    """Version detail including the full operation catalogue."""

    operations: list[ApiOperationRead] = Field(default_factory=list)


class ApiChangedOperation(BaseModel):
    """One changed operation in the concise compare result."""

    operation_key: str
    change_type: Literal["added", "removed", "modified"]
    tool_name: str | None = None
    method: HttpMethod | None = None
    path: str | None = None
    summary: str | None = None
    api_description: str | None = None
    changes: list[str] = Field(default_factory=list)


class ApiCandidateOperation(BaseModel):
    """Candidate catalogue entry with copy-forward curation defaults."""

    operation_key: str
    operation_id: str | None = None
    method: HttpMethod
    path: str
    summary: str | None = None
    api_description: str | None = None
    curated_description: str | None = None
    effective_description: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    response_schema: dict[str, Any] | None = None
    tool_name: str
    is_selected: bool = False
    change_type: Literal["added", "removed", "modified", "unchanged"] = "unchanged"
    changes: list[str] = Field(default_factory=list)


class ApiCandidateSpecMeta(BaseModel):
    source_format: ApiSpecSourceFormat
    spec_title: str
    spec_version: str
    base_url: str
    source_url: str | None = None
    content_hash: str
    parse_status: ApiSpecParseStatus
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class ApiVersionCompareRequest(BaseModel):
    """Candidate specification compare request (content, spec_content or source_url)."""

    content: str | None = None
    spec_content: str | None = None
    source_url: str | None = None
    source_format: ApiSpecSourceFormat | None = None

    @model_validator(mode="after")
    def _require_content(self) -> "ApiVersionCompareRequest":
        if not (self.content or self.spec_content or (self.source_url or "").strip()):
            raise ValueError(
                "Provide the candidate specification in 'content' (or 'spec_content') "
                "or provide a 'source_url' to retrieve it from."
            )
        return self

    @property
    def resolved_content(self) -> str:
        return (self.content or self.spec_content or "").strip()

    @property
    def resolved_source_url(self) -> str | None:
        text = (self.source_url or "").strip()
        return text or None


class ApiVersionCompareResult(BaseModel):
    base_version_id: uuid.UUID | None = None
    base_version_number: int | None = None
    candidate: ApiCandidateSpecMeta
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    changed_operations: list[ApiChangedOperation] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    candidate_catalogue: list[ApiCandidateOperation] = Field(default_factory=list)


class ApiVersionOperationUpdateItem(BaseModel):
    """In-place curation item (exposure toggle and/or description)."""

    operation_key: Annotated[str, StringConstraints(min_length=1, max_length=400)]
    is_selected: bool | None = None
    curated_description: str | None = None


class ApiVersionOperationsUpdateRequest(BaseModel):
    operations: list[ApiVersionOperationUpdateItem] = Field(min_length=1)


class ApiVersionSaveRequest(ApiVersionCompareRequest):
    """Save-upgrade request: candidate spec plus optional curation overrides."""

    operations: list[ApiVersionOperationUpdateItem] = Field(default_factory=list)


class ApiVersionSaveResponse(BaseModel):
    changed: bool
    message: str
    version: ApiIntegrationVersionSummary | None = None
    base_version_id: uuid.UUID | None = None
    change_summary: dict[str, Any] | None = None
    counts: dict[str, int] | None = None
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class ApiVersionOperationsResult(BaseModel):
    version_id: uuid.UUID
    version_number: int | None = None
    version_status: ApiVersionStatus
    editable: bool = True
    is_active: bool = False
    is_live: bool = False
    server_status: McpServerStatus | str | None = None
    exposed_count: int = 0
    catalogue_count: int = 0
    updated: list[dict[str, Any]] = Field(default_factory=list)
    operations: list[ApiOperationRead] = Field(default_factory=list)


class ApiVersionActivationResponse(BaseModel):
    integration_id: uuid.UUID
    active_version_id: uuid.UUID
    active_version_number: int | None = None
    activated_version: ApiIntegrationVersionSummary
    demoted_version: ApiIntegrationVersionSummary | None = None
    integration_status: McpServerStatus | str
    exposed_count: int = 0
    catalogue_count: int = 0
    tool_count: int = 0
    message: str = "Version activated."


class ApiVersionDiscardResponse(BaseModel):
    discarded_version_id: uuid.UUID
    version_number: int | None = None
    message: str = "Version discarded."


class ApiOperationTestRequest(BaseModel):
    """Request to try one operation from a version against the configured sessions."""

    operation_key: str
    session_id: uuid.UUID | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)


class ApiOperationTestResponse(BaseModel):
    """Result of trying an API operation (no credential material)."""

    success: bool
    result: dict[str, Any] | None = None
    error: str | None = None
    raw_response: dict[str, Any] | None = None


# ── Sessions ─────────────────────────────────────────────────────────────────


class ApiSessionCreate(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: str | None = None
    auth_type: str = "api_key"
    #: Write-only credentials — encrypted at rest, never serialized.
    credentials: dict[str, Any] | None = None
    credential_config: dict[str, Any] | None = None
    identity_subject: str | None = None
    identity_binding: dict[str, Any] | None = None
    is_default: bool | None = None
    is_active: bool = True

    @field_validator("auth_type", mode="before")
    @classmethod
    def _check_auth_type(cls, value: Any) -> str:
        return _validate_api_auth_type(value if value is not None else "api_key")


class ApiSessionUpdate(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    description: str | None = None
    auth_type: str | None = None
    #: Write-only; omission preserves the stored credentials.
    credentials: dict[str, Any] | None = None
    credential_config: dict[str, Any] | None = None
    identity_subject: str | None = None
    identity_binding: dict[str, Any] | None = None
    is_default: bool | None = None
    is_active: bool | None = None

    @field_validator("auth_type", mode="before")
    @classmethod
    def _check_auth_type(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _validate_api_auth_type(value)


class ApiSessionRead(BaseModel):
    """Session read model — configured indicators only, never credentials."""

    id: uuid.UUID
    server_id: uuid.UUID
    integration_id: uuid.UUID | None = None
    name: str
    description: str | None = None
    auth_type: ApiSessionAuthType
    credential_requirement: CredentialRequirement | None = None
    credential_config: dict[str, Any] | None = None
    credentials_configured: bool = False
    has_credentials: bool = False
    is_active: bool = True
    is_default: bool = False
    usable_for_activation: bool = False
    identity_subject: str | None = None
    identity_binding: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ── Integrations ─────────────────────────────────────────────────────────────


class ApiIntegrationCreate(BaseModel):
    name: NameStr
    slug: SlugStr
    description: str | None = None

    @field_validator("name", "slug")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("slug")
    @classmethod
    def _lower_slug(cls, value: str) -> str:
        return value.lower()


class ApiIntegrationUpdate(BaseModel):
    name: NameStr | None = None
    slug: SlugStr | None = None
    description: str | None = None

    @field_validator("name", "slug")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value


class ApiIntegrationSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    kind: str = "api"
    status: McpServerStatus | str
    base_url: str = ""
    active_version_id: uuid.UUID | None = None
    active_version_number: int | None = None
    active_version: ApiIntegrationVersionSummary | None = None
    latest_version: ApiIntegrationVersionSummary | None = None
    version_count: int = 0
    exposed_count: int = 0
    catalogue_count: int = 0
    session_count: int = 0
    wizard_stage: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    last_updated_at: datetime | None = None


class ApiIntegrationRead(ApiIntegrationSummary):
    """Integration read model (list/detail base)."""


class ApiIntegrationDetail(ApiIntegrationRead):
    catalogue_version_id: uuid.UUID | None = None
    editable_version: ApiIntegrationVersionSummary | None = None
    catalogue: list[ApiOperationRead] = Field(default_factory=list)
    versions: list[ApiIntegrationVersionSummary] = Field(default_factory=list)
    sessions: list[ApiSessionRead] = Field(default_factory=list)


class ApiInitialSpecImportRequest(BaseModel):
    content: str | None = None
    spec_content: str | None = None
    source_url: str | None = None
    source_format: ApiSpecSourceFormat | None = None

    @model_validator(mode="after")
    def _require_content(self) -> "ApiInitialSpecImportRequest":
        if not (self.content or self.spec_content or (self.source_url or "").strip()):
            raise ValueError(
                "Provide the OpenAPI specification in 'content' (or 'spec_content') "
                "or provide a 'source_url' to retrieve it from."
            )
        return self

    @property
    def resolved_content(self) -> str:
        return (self.content or self.spec_content or "").strip()

    @property
    def resolved_source_url(self) -> str | None:
        text = (self.source_url or "").strip()
        return text or None


class ApiSpecFetchRequest(BaseModel):
    """Retrieve an OpenAPI specification document from a URL."""

    url: str


class ApiSpecFetchResponse(BaseModel):
    content: str
    source_url: str
    source_format: ApiSpecSourceFormat


class ApiInitialSpecImportResult(BaseModel):
    integration_id: uuid.UUID
    version: ApiIntegrationVersionSummary
    catalogue: list[ApiOperationRead] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    parse_status: ApiSpecParseStatus
    catalogue_count: int = 0
    exposed_count: int = 0


class ApiActivationResponse(BaseModel):
    integration_id: uuid.UUID
    status: McpServerStatus | str
    active_version_id: uuid.UUID | None = None
    active_version_number: int | None = None
    active_version: ApiIntegrationVersionSummary | None = None
    exposed_count: int = 0
    hidden_tool_count: int = 0
    message: str = ""
