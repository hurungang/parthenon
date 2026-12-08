# Module: data-types — Tech Spec

## Overview

The **Data Type Registry** is a centralized, Control Center-owned contract registry that defines reusable typed input and output schemas for agent types. A data type is the single **contract unit**: it is stored as a canonical JSON Schema definition (`schema`) with the guided field list (`fields`) as a regenerated projection, and can also be edited through a schema-source view. Each type describes named fields — primitives (string, multi-line text, number, boolean, date, enum) plus one-level child references and lists of primitives or children — with required flags, defaults, descriptions and enum values.

Agent Types reference data types as their **input** contract and/or — when the declared result type is `typed` — their **output** contract. At dispatch, Control Center resolves the agent's contracts into one read-only snapshot (with one level of child expansion); Agent Runtime validates input before execution and output before completion and returns an Agent Result Envelope. The frontend provides the registry editor (guided and source tabs over one definition), the in-dialog contract preview, the structured input form at launch, and the outputs/repository pages that render from the envelope.

The module is owned entirely by **Control Center** — all database tables, services, and API endpoints reside within CC. Agent Runtime has no direct database access; it interacts via mTLS-protected internal endpoints.

**Rules.** Child references are one level, same-tenant and never self-referencing (enforced by the service layer, not a composite FK). Deletion is blocked while any dependent exists and the conflict names its dependents: parent data types (with field names), agent types split into input and output consumers, and decision tools **through their input contract only** — the retired legacy output reference uses `ON DELETE SET NULL` and never blocks deletion. Definition, guided projection and child-reference rows are written in one transaction; a reconcile path detects and repairs projection drift.

---

## Key Components

### Backend — Models

| Component | Description |
|-----------|-------------|
| `AgentDataType` | SQLAlchemy model for a data type: `name`/`slug` unique per tenant, `schema` (canonical JSON Schema definition), `schema_version`, `is_guided_representable`, and `fields` (JSON guided projection regenerated from `schema`). Legacy rows without `schema` derive a definition from `fields` until first save. |
| `AgentDataTypeChildReference` | One-level child-reference projection: parent data type, child data type, field name, list flag, tenant; unique per `(parent, field_name)`; parent cascade / child restrict. |
| `AgentOutput` | Typed execution result: `data_type_id` FK, `agent_type_id` FK, `execution_session_id` FK, `field_values` (JSONB), `result_type`, `validation_status`, `raw_output` fallback. Linked from `AgentJob.output_id`. |
| `AgentOutputValidationStatus` | Python StrEnum: `valid`, `validation_error` |

### Backend — Services

| Component | Description |
|-----------|-------------|
| `schema_canonicalizer` | Pure conversion between the guided field list and the canonical definition; child extraction; guided-representability; field-level validation of the supported subset; projection drift detection and regeneration; definition resolution for legacy rows. |
| `ChildReferenceService` | Persists and validates the child-reference projection (same-tenant, one-level, no self-reference), regenerates it wholesale per parent in the caller's transaction, and lists dependents for deletion protection (decision tools through their input only). |
| `DataTypeService` | Single write path for definition + projection + child rows. Create/update accept either editor view, make the definition authoritative, regenerate the projection in the same transaction, return dependent parents on edit, and expose reconcile/repair. Delete is blocked with named dependents (parent data types, agent input/output consumers, decision tools consuming the type as input). |
| `OutputService` | Typed output persistence and querying. `save_typed()` creates an `AgentOutput` row (declared result type included) and wires its ID back to `AgentJob.output_id`. Filters include result type and validation status; CSV export carries both. |
| `SchemaValidationService` | Validates a payload against a resolved data type for both input (pre-dispatch) and output (post-run): required presence, type conformance, enum membership, list shape and one-level child shape. Returns field-level `ValidationResult`. |

### Backend — Public API Routers

| Component | Description |
|-----------|-------------|
| `DataTypeRouter` | JWT-protected CRUD router at `/api/v1/data-types`: canonical definition or guided fields on write, canonical definition/representability/child references/dependents on read, expanded `usage=true`, and validate-only source mode. Permission: `RT_AGENT_DATA_TYPES`. |
| `OutputRouter` (public) | JWT-protected query router at `/api/v1/agent-outputs`. Paginated listing with filters (data type, agent type, date range, result type, validation status). CSV export at `/api/v1/agent-outputs/export`. Permission: `RT_AGENT_OUTPUTS`, `"read"`. |

### Backend — Internal Endpoints

| Component | Description |
|-----------|-------------|
| `POST /api/v1/internal/validate-output` | mTLS-protected. Accepts a data type + payload (used for both input and output). Returns `ValidationResult` with field-level errors and the validation-status vocabulary used by the envelope. |
| `POST /api/v1/internal/agent-outputs` | mTLS-protected. Persists a typed output record with its declared result type. Verifies data type and agent type exist. Returns `AgentOutputResponse` with resolved names. |
| `GET /api/v1/internal/agent-outputs` | mTLS-protected. Queries typed outputs with filters (including result type and validation status) and pagination. Resolves names per result. Used by `query_result` system tool. |

### Backend — Schemas

| Component | Description |
|-----------|-------------|
| `DataTypeFieldType` | String enum: `string`, `number`, `boolean`, `date`, `datetime`, `enum`, `child`. Multi-line text is a `string` field carrying the canonical `x-parthenon-multiline` extension (presented as `text` in the guided projection) |
| `DataTypeFieldCreate` / `DataTypeFieldResponse` | Field definition: name, type, description, enum_values, required, default, list flag, child data type |
| `DataTypeCreate` / `DataTypeUpdate` / `DataTypeResponse` | CRUD contracts accepting a canonical definition or a guided field list; responses carry the canonical definition, representability and child/parent references |
| `DataTypeValidateSourceRequest` / `DataTypeValidateSourceResponse` | Validate-only source-mode contract (problems, representability, resolved projection) |
| `DataTypeUsageInfo` / `DataTypeListResponse` | Paginated list plus expanded consumers (parent data types with field names; agent types split input/output) |
| `AgentOutputCreate` / `AgentOutputResponse` / `AgentOutputListResponse` | Output record contracts incl. declared result type |
| `ValidationResult` | `{valid: bool, errors: list[{field, message, remedy?}]}` |

### Frontend — Pages

| Component | Description |
|-----------|-------------|
| `DataTypesPage` | Admin page listing data types with create/edit/delete, pagination, search, field count and consumer display. Delete shows named dependents and stays disabled while any exist. |
| `AgentOutputsPage` | Outputs page: filter bar (data type, agent type, date range, result type, validation status), envelope-driven columns, validation badges, CSV export, row detail drawer. |

### Frontend — Dialogs & Components

| Component | Description |
|-----------|-------------|
| `DataTypeFormDialog` | Create/edit dialog: guided and schema-source tabs over one definition, live resolved preview, list toggle, child picker with one-level constraints, non-representable banner, consumer warning. Tab switching never mutates the definition unless applied/saved. Follows the Dialog Error Handling Standard. |
| `DataTypeSchemaSourceEditor` | Source view: paste, validate, apply to guided fields, copy, non-representable notice. |
| `ContractSchemaPreview` | Read-only input/output contract preview inside the agent type dialog (fields, types, allowed values, required, list markers, one child level), updating on selection change. |
| `StructuredInputForm` | Launch-time form generated from the input contract: nested child groups, repeatable list rows, typed controls (multiline textarea for text fields), field name and description, field-level validation. |
| `AgentOutputDetailDrawer` | Output detail drawer: metadata, declared result type, validation status/verdict, `TypedOutputRenderer`, validation-error banner and raw fallback. |
| `TypedOutputRenderer` | Renders typed payload fields structurally, including list and child fields, with type-aware sub-renderers. |
| `OutputTypeResultTab` | Envelope-driven result rendering with a visible declared result type; typed payloads render structurally, text as markdown, validation failure shows the recorded verdict with raw fallback. |

### Frontend — Hooks

| Component | Description |
|-----------|-------------|
| `useDataTypes` | React Query hook for paginated data type list (`GET /api/v1/data-types`). Query key: `['data-types', params]`. |
| `useDataTypesWithUsage` | React Query hook: data types with referencing agent type counts (`GET /api/v1/data-types?usage=true`). Query key: `['data-types', 'usage']`. |
| `useDataType` | React Query hook: single data type by ID. Enabled only when ID is truthy. |
| `useCreateDataType` / `useUpdateDataType` / `useDeleteDataType` | React Query mutations with cache invalidation on `['data-types']` and `['data-types', 'usage']`. |
| `fetchDataTypeUsage` | Standalone function to fetch referencing agent types for delete-guard UI. |
| `useAgentOutputs` | React Query hook: paginated agent outputs query with filter/pagination params. Query key: `['agent-outputs', params]`. |
| `useExportAgentOutputs` | React Query mutation: `GET /api/v1/agent-outputs/export` as blob download; filename: `agent-outputs-{date}.csv`. |

### Frontend — Types

| Component | Description |
|-----------|-------------|
| `DataTypeFieldType` | Union: `'string' \| 'text' \| 'number' \| 'boolean' \| 'date' \| 'datetime' \| 'enum' \| 'child'` |
| `AgentDataTypeField` | Interface: `{name, description?, type, enum_values?, required?, default?, is_list?, child_data_type_id?, child_data_type_slug?}` |
| `AgentDataType` | Interface: `{id, name, slug, description, schema?, schema_version?, is_guided_representable?, fields[], child_references[], child_reference_count?, dependent_parents[], usage?, created_at, updated_at}` |
| `ReferencingAgentType` / `DataTypeUsageInfo` / `DataTypeConsumer` / `DataTypeParentReference` | Interfaces: legacy consumer reference; expanded usage (referencing/output/input agent types, parent data types, decision tools consuming the type as input, child references, total dependents); consumer id+name; parent with field-specific references |
| `DataTypeCreate` / `DataTypeUpdate` / `DataTypeListResponse` | Request/response types for data type CRUD (canonical definition or guided fields) |
| `AgentOutputResponse` | Interface: `{id, data_type_id, data_type_name, agent_type_id, agent_type_name, execution_session_id, field_values, result_type, validation_status, raw_output, created_at}` |
| `AgentOutputQueryParams` | Interface: `{data_type_id?, agent_type_id?, date_from?, date_to?, result_type?, validation_status?, page?, page_size?}` |
| `AgentOutputListResponse` | Interface: `{items[], total, page, page_size}` |
| `AgentOutputExportParams` | Interface: filter params without pagination for CSV export |

### Frontend — i18n Keys

| Key Group | Description | File |
|-----------|-------------|------|
| `admin.dataTypes.*` | Data types page: title, create, edit, delete, name, slug, description, fields, field editor labels, in-use warning | `frontend/src/i18n/locales/en.json` |
| `nav.dataTypes` | Sidebar "Data Types" label | `frontend/src/i18n/locales/en.json` |
| `admin.agentOutputs.*` | Agent outputs page: title, filters, export, columns, status labels, detail drawer | `frontend/src/i18n/locales/en.json` |
| `nav.agentOutputs` | Sidebar "Agent Outputs" label | `frontend/src/i18n/locales/en.json` |
| `agents.types.outputDataType` | "Output Data Type" form label | `frontend/src/i18n/locales/en.json` |
| `typedField.*` | Type-aware field renderer strings: true, false, null, empty | `frontend/src/i18n/locales/en.json` |

---

## API Endpoints

### Public (JWT-protected)

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/data-types` | List data types (paginated, searchable). Response includes canonical definition summary, guided-representability and child-reference count; `?usage=true` adds parent data types + agent consumers split input/output. |
| `POST` | `/api/v1/data-types` | Create from a guided field list or a canonical definition; validates child rules, list flags, duplicate names, at least one field. Returns 201. |
| `GET` | `/api/v1/data-types/{id}` | Detail with canonical definition, guided-representability, child references and named dependents. |
| `PUT` | `/api/v1/data-types/{id}` | Update (same acceptance/validation); regenerates the guided projection and child references; returns dependent parents. |
| `DELETE` | `/api/v1/data-types/{id}` | Delete. 204 on success, 409 with named dependents (parent data types with field names, agent input/output consumers, decision tools consuming the type as input). A legacy decision-tool output reference no longer blocks deletion. |
| `POST` | `/api/v1/data-types/validate-source` | Validate-only source-mode definition; returns field problems and the guided-representability verdict without persisting. Declared before the identifier route. |
| `GET` | `/api/v1/agent-outputs` | Query typed outputs with filters (incl. result type and validation status) and pagination. |
| `GET` | `/api/v1/agent-outputs/export` | CSV export of filtered outputs incl. result type and validation status. `text/csv` streaming response. |
| `GET` | `/api/v1/agent-outputs/auto` | Non-typed results rendered from the envelope, with resolved result type and validation status. |

### Internal (mTLS-protected, for Agent Runtime)

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/api/v1/internal/validate-output` | Validate payload against a data type schema. |
| `POST` | `/api/v1/internal/agent-outputs` | Persist a typed output record. |
| `GET` | `/api/v1/internal/agent-outputs` | Query typed outputs with filters. |

### Error Codes

| Status | Context | Meaning |
|--------|---------|---------|
| 409 | `DELETE /data-types/{id}` | One or more dependents exist. Body names parent data types (with field names), agent input/output consumers and decision tools (input reference only). |
| 422 | `POST/PUT /data-types` | Validation failure: duplicate name/slug, empty definition, unsupported schema subset, duplicate field names, invalid child reference, list/child rule violation. |
| 404 | `GET /data-types/{id}` | Data type not found (or outside the caller's tenant). |

> Decision tools consume a data type as input only. Their legacy `output_data_type_id` is retired, its FK is `ON DELETE SET NULL`, and it is excluded from usage/dependent listings and deletion protection.

---

## Code Reference Map

### Backend Models

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `AgentDataType` | model | Registry entity: `schema` (canonical definition), `schema_version`, `is_guided_representable`, `fields` (guided projection), tenant-scoped name/slug uniqueness | `backend/app/db/models/agent_data_type.py` |
| `AgentDataTypeChildReference` | model | One-level child-reference projection (parent, child, field name, list flag, tenant) | `backend/app/db/models/agent_data_type.py` |
| `AgentOutput` | model | Typed execution result: `data_type_id` FK, `agent_type_id` FK, `execution_session_id` FK, `field_values`, `result_type`, `validation_status`, `raw_output`, timestamps | `backend/app/db/models/agent_output.py` |
| `AgentOutputValidationStatus` | enum | `valid`, `validation_error` | `backend/app/db/models/agent_output.py` |

### Backend Schemas

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `DataTypeFieldType` | enum | `string`, `number`, `boolean`, `date`, `datetime`, `enum`, `child`; multi-line text is `string` + canonical `x-parthenon-multiline` | `backend/app/schemas/data_types.py` |
| `DataTypeFieldCreate` | schema | Field definition: name, type, description, enum_values, required, default, list flag, child reference | `backend/app/schemas/data_types.py` |
| `DataTypeFieldResponse` | schema | Field projection in responses incl. list flag and child identity | `backend/app/schemas/data_types.py` |
| `DataTypeCreate` | schema | Create payload: canonical definition or guided field list | `backend/app/schemas/data_types.py` |
| `DataTypeUpdate` | schema | Update payload: same acceptance rules | `backend/app/schemas/data_types.py` |
| `DataTypeResponse` | schema | Detail response incl. canonical definition, guided-representability and child references | `backend/app/schemas/data_types.py` |
| `DataTypeChildReferenceResponse` / `DataTypeParentReference` | schemas | Child rows (parent side) and parent references (viewed type as a child, with field names/list flags) | `backend/app/schemas/data_types.py` |
| `DataTypeValidateSourceRequest` / `DataTypeValidateSourceResponse` | schemas | Validate-only source definition and its result (problems, representability, resolved projection) | `backend/app/schemas/data_types.py` |
| `DataTypeListResponse` | schema | Paginated list carrying usage and referencing maps | `backend/app/schemas/data_types.py` |
| `DataTypeUsageInfo` | schema | Usage info: parent data types and agent types split by input and output | `backend/app/schemas/data_types.py` |
| `AgentOutputCreate` | schema | Create request (internal): data type, agent type, session, payload, declared result type, validation status, raw fallback | `backend/app/schemas/agent_outputs.py` |
| `AgentOutputResponse` | schema | Response with resolved names and declared result type | `backend/app/schemas/agent_outputs.py` |
| `AutoOutputItem.result_type` / `.validation_status` | fields | Non-typed output list facts resolved from the envelope read path | `backend/app/schemas/agent_outputs.py` |
| `AgentOutputQueryParams` | schema | Filter/pagination params for output queries | `backend/app/schemas/agent_outputs.py` |
| `AgentOutputListResponse` | schema | Paginated list wrapper | `backend/app/schemas/agent_outputs.py` |
| `ValidationResult` | schema | `{valid: bool, errors: list[FieldError]}` | `backend/app/schemas/agent_outputs.py` |

### Backend Services

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `DataTypeService` | class | Single write path for definition + projection + child rows: create/get/get_by_slug/update/delete (guarded), list, count_usage, reconcile_projections | `backend/app/services/data_types/service.py` |
| `DataTypeConflictError` | exception | 409 — deletion blocked by named dependents | `backend/app/services/data_types/service.py` |
| `DataTypeNotFoundError` / `DataTypeDuplicateError` | exceptions | 404 not found / 409 duplicate name or slug | `backend/app/services/data_types/service.py` |
| `DataTypeSaveResult` | dataclass | Create/update result: the row plus dependent parents for the edit-time warning | `backend/app/services/data_types/service.py` |
| `schema_canonicalizer` | module | Guided↔canonical conversion, child extraction, representability, supported-subset validation, drift detection/regeneration, legacy definition resolution | `backend/app/services/data_types/schema_canonicalizer.py` |
| `fields_to_schema` / `schema_to_fields` | functions | Project the guided field list into the canonical definition and back | `backend/app/services/data_types/schema_canonicalizer.py` |
| `extract_child_references` / `is_guided_representable` | functions | Derive child-reference rows and report guided-editor representability | `backend/app/services/data_types/schema_canonicalizer.py` |
| `detect_projection_drift` / `validate_schema` / `regenerate_projection` / `resolve_definition` | functions | Drift detection, supported-subset validation, projection regeneration, and legacy row definition resolution | `backend/app/services/data_types/schema_canonicalizer.py` |
| `ChildReferenceService` | class | Regenerates a parent's child rows and enforces same-tenant / one-level / no-self-reference; lists dependents | `backend/app/services/data_types/child_references.py` |
| `sync_for_parent` / `assert_insertable` / `sync_from_definition` / `list_dependents` | methods | Wholesale rewrite, pre-write validation, definition-driven sync, and dependent listing (parents with field names, agent types split input/output, decision tools) | `backend/app/services/data_types/child_references.py` |
| `DataTypeDuplicateError` | exception | 409 — duplicate name or slug | `backend/app/services/data_types/service.py` |
| `OutputService` | class | Persist and query typed outputs: save_typed, list_outputs (filtered), get_output, export_csv | `backend/app/services/outputs/service.py` |
| `SchemaValidationService` | class | Validate payload against data type schema: required fields, type checking, enum membership | `backend/app/services/validation/schema_validation_service.py` |

### Backend Public API Routers

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `DataTypeRouter` | APIRouter | `GET/POST /data-types`, `GET/PUT/DELETE /data-types/{id}`, `POST /data-types/validate-source`; canonical/source acceptance, expanded usage, named dependents; permission: `RT_AGENT_DATA_TYPES` | `backend/app/api/v1/data_types.py` |
| `OutputRouter` (public) | APIRouter | `GET /agent-outputs` (filtered incl. result type/validation, paginated), `GET /agent-outputs/export` (CSV), `GET /agent-outputs/auto`; permission: `RT_AGENT_OUTPUTS`, `"read"` | `backend/app/api/v1/agent_outputs.py` |

### Backend Internal Endpoints

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `InternalOutputsRouter` | APIRouter | mTLS-protected: validate, create, query typed outputs | `backend/app/api/v1/internal/outputs.py` |
| `validate_output` | endpoint | `POST /internal/validate-output` — validate payload against data type schema | `backend/app/api/v1/internal/outputs.py` |
| `create_internal_output` | endpoint | `POST /internal/agent-outputs` — persist typed output (201) | `backend/app/api/v1/internal/outputs.py` |
| `query_internal_outputs` | endpoint | `GET /internal/agent-outputs` — query typed outputs with filters and pagination | `backend/app/api/v1/internal/outputs.py` |
| `RT_AGENT_DATA_TYPES` | constant | Resource type identifier for data type permission checks | `backend/app/core/resource_types.py` |

### Frontend Pages & Components

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `DataTypesPage` | page | Admin data types list with CRUD, pagination, usage display, delete guard | `frontend/src/pages/data-types/DataTypesPage.tsx` |
| `DataTypeFormDialog` | component | Create/edit dialog: guided + source tabs over one definition, list toggle, child picker, preview, non-representable banner, consumer warning; Dialog Error Handling Standard | `frontend/src/components/agents/DataTypeFormDialog.tsx` |
| `DataTypeSchemaSourceEditor` | component | Source view: paste, validate, apply to guided fields, copy, non-representable notice | `frontend/src/components/agents/DataTypeSchemaSourceEditor.tsx` |
| `ContractSchemaPreview` | component | Read-only contract preview used by the agent type dialog (one child level, list markers) | `frontend/src/components/agents/ContractSchemaPreview.tsx` |
| `StructuredInputForm` / `validateStructuredInput` | component / function | Contract-derived launch form (nested groups, repeatable list rows, typed controls) and client-side pre-validation; the server stays authoritative | `frontend/src/components/agents/StructuredInputForm.tsx` |
| `dataTypeContract` helpers (`fieldsToSchema`, `contractPreviewRows`, `childOptions`, `schemaSummary`) | functions | Pure guided↔canonical projection, preview row flattening, child-picker eligibility and summary | `frontend/src/utils/dataTypeContract.ts` |
| `resultContract` helpers (`resolveDisplayedResultType`, `resultTypeBadge`, `isScriptableResultType`, `resultScriptabilityKey`) | functions | Single origin of the displayed result type (server envelope fact → legacy marker), vocabulary narrowed to typed/text | `frontend/src/utils/resultContract.ts` |
| `AgentOutputsPage` | page | Admin outputs page with filter bar, dynamic schema-based columns, CSV export, detail drawer | `frontend/src/pages/agent-outputs/AgentOutputsPage.tsx` |
| `AgentOutputDetailDrawer` | component | Output detail drawer with TypedOutputRenderer, validation error banner, raw fallback | `frontend/src/pages/agent-outputs/AgentOutputDetailDrawer.tsx` |
| `TypedOutputRenderer` | component | Schema-based field-by-field typed output renderer | `frontend/src/components/executions/TypedOutputRenderer.tsx` |
| `TypedFieldRenderers` | module | Type-aware field renderers: BooleanFieldValue, DateFieldValue, EnumFieldValue, NumberFieldValue, StringFieldValue | `frontend/src/components/executions/TypedFieldRenderers.tsx` |
| `OutputTypeResultTab` | component | **MODIFIED**: Detects typed outputs, fetches schema, renders via TypedOutputRenderer | `frontend/src/components/executions/OutputTypeResultTab.tsx` |

### Frontend Hooks

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `useDataTypes` | hook | Paginated data type list; query key: `['data-types', params]` | `frontend/src/hooks/useDataTypes.ts` |
| `useDataTypesWithUsage` | hook | Data types with usage counts; query key: `['data-types', 'usage']` | `frontend/src/hooks/useDataTypes.ts` |
| `useDataType` | hook | Single data type by ID | `frontend/src/hooks/useDataTypes.ts` |
| `useCreateDataType` | hook | Create mutation; invalidates `['data-types']` | `frontend/src/hooks/useDataTypes.ts` |
| `useUpdateDataType` | hook | Update mutation; invalidates `['data-types']` | `frontend/src/hooks/useDataTypes.ts` |
| `useDeleteDataType` | hook | Delete mutation; invalidates data types cache | `frontend/src/hooks/useDataTypes.ts` |
| `fetchDataTypeUsage` | function | Fetch referencing agent types for delete guard | `frontend/src/hooks/useDataTypes.ts` |
| `useAgentOutputs` | hook | Paginated outputs query; query key: `['agent-outputs', params]` | `frontend/src/hooks/useAgentOutputs.ts` |
| `useExportAgentOutputs` | hook | CSV export mutation as blob download | `frontend/src/hooks/useAgentOutputs.ts` |

### Frontend Types

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `DataTypeFieldType` | type | `'string' \| 'text' \| 'number' \| 'boolean' \| 'date' \| 'enum' \| child` | `frontend/src/types/index.ts` |
| `AgentDataTypeField` | interface | Field: name, type, description, enum_values?, required?, default, list flag, child reference | `frontend/src/types/index.ts` |
| `AgentDataType` | interface | `{id, name, slug, description, schema, schema_version, is_guided_representable, fields[], child_references[], created_at, updated_at}` | `frontend/src/types/index.ts` |
| `ReferencingAgentType` | interface | Consumer reference with kind (input, output, child) and field name | `frontend/src/types/index.ts` |
| `DataTypeCreate` | interface | Create payload: name, slug, description?, fields[] | `frontend/src/types/index.ts` |
| `DataTypeUpdate` | interface | Update payload: all fields optional | `frontend/src/types/index.ts` |
| `DataTypeListResponse` | interface | Paginated list: items[], total, page, page_size, usage? | `frontend/src/types/index.ts` |
| `AgentOutputResponse` | interface | Output record with resolved data_type_name and agent_type_name | `frontend/src/types/index.ts` |
| `AgentOutputQueryParams` | interface | Filter params: data_type_id, agent_type_id, date_from, date_to, page, page_size | `frontend/src/types/index.ts` |
| `AgentOutputListResponse` | interface | `{items[], total, page, page_size}` | `frontend/src/types/index.ts` |
| `AgentOutputExportParams` | interface | Export filter params (no pagination) | `frontend/src/types/index.ts` |

### Test Files

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `test_data_types_api.py` | test | Backend: DataTypeService/Controller CRUD, duplicate detection, pagination, search | `backend/tests/test_data_types_api.py` |
| `test_output_validation.py` | test | Backend: SchemaValidationService — required, type, enum checks | `backend/tests/test_output_validation.py` |
| `test_agent_outputs_api.py` | test | Backend: OutputService and endpoints — persistence, query, export | `backend/tests/test_agent_outputs_api.py` |
| `test_query_result_tool.py` | test | Backend: query_result tool flow — name resolution, filters, 404 | `backend/tests/test_query_result_tool.py` |
| `DataTypesPage.test.tsx` | test | Frontend: renders title, list, CRUD buttons, empty/loading states | `frontend/src/__tests__/DataTypesPage.test.tsx` |
| `AgentOutputsPage.test.tsx` | test | Frontend: renders filters, dynamic columns, export, status chips | `frontend/src/__tests__/AgentOutputsPage.test.tsx` |
| `AgentOutputDetailDrawer.test.tsx` | test | Frontend: renders typed fields, validation error, raw fallback | `frontend/src/__tests__/AgentOutputDetailDrawer.test.tsx` |
| `DataTypeFormDialog.test.tsx` | test | Frontend: create/edit modes, field add/remove, validation | `frontend/src/__tests__/DataTypeFormDialog.test.tsx` |
| `OutputTypeResultTab.test.tsx` | test | Frontend: typed output rendering, validation error display | `frontend/src/__tests__/OutputTypeResultTab.test.tsx` |
| `TypedOutputRenderer.test.tsx` | test | Frontend: all field type renderers, empty/null states, list and child fields | `frontend/src/__tests__/TypedOutputRenderer.test.tsx` |
| `test_contract_matrix_regression` / `test_cross_surface_consistency` | suites | Full contract resolution matrix (task/conversational/legacy states) and cross-surface consistency of status, declared type and payload format | `backend/tests/test_contract_matrix_regression.py`, `backend/tests/test_cross_surface_consistency.py` |
| `DataTypeFormDialog.test.tsx` (source tabs) / `ContractSchemaPreview` coverage | frontend tests | Guided/source tabs, child constraints, list toggle, representability, preview | `frontend/src/__tests__/DataTypeFormDialog.test.tsx` |

### Alembic Migrations

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `a69529d1090f` | migration | Creates `agent_data_types` table | `backend/alembic/versions/a69529d1090f_add_agent_data_types_table.py` |
| `3131c85e74e0` | migration | Creates `agent_outputs` table + `output_id` FK on `agent_jobs` | `backend/alembic/versions/3131c85e74e0_add_agent_outputs_table_and_output_id_.py` |
| `76078a3ecff2` | migration | Adds `output_data_type_id` FK to `agent_types` | `backend/alembic/versions/76078a3ecff2_add_output_data_type_id_to_agent_types.py` |
| `a1d4e8f2b3c5` | migration | Data migration: backfills typed agent types | `backend/alembic/versions/a1d4e8f2b3c5_migrate_existing_typed_agent_types.py` |
| `fda207236c60` | migration | Unified I/O contract structure: canonical `schema`/`schema_version`/`is_guided_representable`, child-reference table, agent-type input data type and result columns | `backend/alembic/versions/fda207236c60_unified_agent_io_contract_structure.py` |
| `049a7cbb10a8` | migration | Unified I/O contract backfill: derives canonical definitions from legacy `fields`, backfills result types, adds indexes | `backend/alembic/versions/049a7cbb10a8_unified_agent_io_contract_backfill.py` |

---

## Data Access Patterns

### Data Type Registry

Data types are created, read, updated, and deleted exclusively through CC API endpoints. The `agent_data_types` table is read by:
- **SchemaValidationService** — fetches the resolved schema for input validation (pre-dispatch) and output validation (execution completion)
- **Contract resolution** — resolves the agent's input/output contracts into the immutable snapshot handed to Agent Runtime
- **CC API layer** — resolves data type ID to name/identity for response enrichment
- **Agent Runtime indirectly** — AR never queries the table directly; it calls CC internal endpoints

### Output Persistence

Two-phase write via CC internal API during agent execution completion:
1. **Phase 1 — Validation:** AR calls `POST /internal/validate-output` with the payload and resolved data type. CC fetches the schema, validates fields (including list/child shape), and returns `{valid, errors[]}` with the status vocabulary.
2. **Phase 2 — Persistence:** AR calls `POST /internal/agent-outputs` with the envelope facts and payload. CC creates the `AgentOutput` row and updates `AgentJob.output_id`. If validation failed, the record is still persisted with `validation_status = validation_error` and `raw_output` as fallback.

The same validation endpoint is used **before** execution for input contracts (typed submissions and A2A delegation). Invalid input returns field-level errors and starts no session.

### Backward Compatibility

Legacy states remain readable without rewriting stored values:
- Rows with only `fields` derive a canonical definition on read; they gain a real definition on first save.
- Agent types with legacy `auto` / `markdown` / `json` result values read as `text`; `typed` without a data type reads as `text`; legacy free-text schemas are read-only and non-enforcing.
- `OutputTypeResultTab` renders from the envelope/declared type; historical results keep their original payload.
- `save_result` remains retired from the active agent tool path; `save_data` covers intermediate saves and the runtime completion flow covers the final result.
