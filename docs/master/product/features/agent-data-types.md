# Agent Data Type Registry

## Overview
The Agent Data Type Registry provides a centralized catalogue where platform administrators define reusable, typed schemas — each composed of named fields with declared types (string, number, boolean, date, datetime, enum, and multi-line text). A data type is the platform's **single contract unit**: the same registry entry defines an agent's input and/or its output, and the input data type that user-defined [decision tools](decision-tools.md) consume — their authors select existing data types read-only when defining a tool, while a decision tool's returned shape is the answer contract derived from its questions, not a second data type. A structure such as a passenger list — a request with a list of passengers, each with a name, an adult/child/infant type, and a bag count — can be modelled entirely in the registry, with no hand-written schema. Administrators edit one definition through two interchangeable views (a guided field editor and a schema source view), lifetime safeguards protect consumers, and changes propagate everywhere the data type is used.

## Business Goals
- Eliminate schema duplication by providing one centralized, reusable data type catalogue that all agent types and decision tools reference.
- Define an agent's input and output once: a single registry entry serves as both contracts, so nothing has to be maintained twice or allowed to disagree.
- Ensure consistency of agent result structures across the platform so operators and downstream systems can rely on predictable formats.
- Cut the cost of typed input: realistic structures (for example a list of sub-records) are described and entered in the product rather than hand-written.
- Simplify governance by giving administrators a single place to create, audit, and maintain schemas, and to see who depends on each one.
- Protect data integrity by blocking deletion of a data type that anything still consumes.

## Who Uses It
- **Platform Administrators**: Create, edit, and maintain the data type catalogue; govern which contracts are available for agent type and decision tool assignment.
- **Agent Designers / SOP Authors**: Reference registered data types when configuring agent types to define both input and output, and to model realistic nested structures.
- **Operators**: Enter structured input in forms generated from the data type and read typed results rendered from the same definition.
- **Compliance & Audit Staff**: Review the registry to verify which schemas are in use and trace them back to their consumers.

## What It Does
- Provides a dedicated admin page for viewing, creating, editing, and deleting data types.
- Each data type has a unique name, an optional description, and a list of typed fields.
- Each field has a name, a description, and one of seven types: string, number, boolean, date, datetime, enum, or multi-line text. Enum fields also define a set of allowed values. Field names and descriptions are captured in the definition and shown where the field is edited and entered.
- Any field — primitive or child reference — can be marked as a list, so repeatable values and repeatable sub-records are modelled directly.
- A field may reference another registered data type as a **child**, as a single value or as a list of that child type. Child references are **one level only** and may only target a data type in the same tenant; deeper chains and cross-tenant references are rejected with a clear message naming the problem.
- The editor offers two views over the **same** definition: a guided field editor and a schema source view into which a schema can be pasted and from which it can be copied. Switching views never silently discards content; a definition the guided view cannot fully display is preserved and reported as such, and a definition the product cannot represent is rejected on save with a message pointing at the specific issue.
- At least one field is required per data type; the registry enforces this on create and update, identically from either view.
- Duplicate data type names are rejected with a clear error message.
- Delete operations are blocked while the data type is still referenced — by an agent type as its input or output contract, by a decision tool as its input, or by a parent data type as a child reference. The error names the dependents (including the parent field names), so the administrator can reassign or remove those references before retrying. A legacy output reference from an older decision tool no longer blocks deletion.
- Editing a data type that is used as a child warns that the change affects every consumer of that child.
- Once a data type is deleted, its name becomes available for reuse as a new data type.
- After any create, edit, or delete operation, the data types list refreshes automatically without manual page reload.
- Agent types that reference a data type display the data type name as a contract badge in list and detail views; the same definition powers the agent type dialog's read-only contract preview.
- Conversational agent types cannot be assigned any data type — neither input nor output — because they are fixed to text.
- Data type creation is also available inline from the Agent Management Panel when configuring an agent's input or output; inline creation follows the same registry rules.
- Data types can also be created and updated conversationally through the [Control Center Assistant](control-center-assistant.md), which covers the same create/read/update capability set as this page (including the field-set rules, list flags, child references, and duplicate-name rejection) — with the same permission enforcement, preview-and-approve step, and no deletion.

## User Stories
- As a **Platform Administrator**, I want to create a new data type with named, typed fields, so that I can define one reusable contract for my agent types.
- As a **Platform Administrator**, I want to edit an existing data type to add, remove, or modify fields, so that I can adapt schemas as business requirements change.
- As an **Agent Designer**, I want one data type to define both an agent's input and its output, so that I define a contract once instead of maintaining two definitions that can disagree.
- As an **Agent Designer**, I want to reference a child data type as a single value or a list, so that structures like a passenger list are described in the product instead of hand-written.
- As an **Agent Designer**, I want a limit of one child level, so that schemas stay reviewable and no one accidentally builds an unbounded nested model.
- As a **Platform Administrator**, I want to switch between a guided field editor and a schema source view, so that I can paste or copy a schema when that is faster and still trust both views agree.
- As a **Platform Administrator**, I want to delete a data type that is no longer needed, so that I can keep the registry clean — but I expect the system to block deletion while anything still uses it, naming every dependent.
- As a **Platform Administrator**, I want the registry to reject duplicate data type names and deeper or cross-tenant child references, so that problems are caught before consumers are broken.
- As an **Agent Designer**, I want to browse the registry to see which data types are available, so that I can choose the right contract when configuring a new agent type.

## Acceptance Criteria
- Administrators can create a new data type with a unique name, optional description, and at least one typed field (string, number, boolean, date, datetime, enum with allowed values, or multi-line text).
- Every field carries a name and a description; both are shown in the definition editor, and the description is shown as guidance where the field is entered.
- Created data types appear immediately in the data types list with all fields correctly displayed.
- Administrators can open an existing data type for editing; the form pre-populates with current values.
- After saving edits, the data types list refreshes automatically to show updated values without manual page reload.
- Administrators can delete a data type after confirming a delete dialog.
- Deletion is blocked while the data type is still used — as an agent type's input or output contract, by a decision tool as its input, or as a parent data type's child reference — and the error clearly names the dependents, including the parent field names where applicable.
- After a successful deletion, the data type is removed from the list, and its name can be reused for a new data type.
- The system rejects data type creation without at least one field and rejects duplicate names with clear error messages.
- Enum fields enforce at least one allowed value; empty enum definitions are rejected.
- A field can reference another data type as a child, as a single value or as a list; the child's structure is shown in the definition and in any preview.
- Child references are limited to one level: a data type used as a child cannot itself reference another data type, and attempting a deeper chain is rejected with a clear message.
- Child references resolve only within the same tenant; a reference to another tenant's data type is rejected with a clear message.
- Any field — primitive or child reference — can be marked as a list, and list fields are entered as repeatable rows wherever the data type is used.
- The editor offers a guided field editor and a schema source view over the same definition; switching views never silently changes or discards content.
- A definition the guided view cannot fully display is preserved and the user is told the guided view cannot fully show it; a definition the product cannot represent is rejected on save with a message naming the specific problem.
- Saving from either view updates the same data type, and every other surface that displays it reflects the change on next load.
- Duplicate and required-field validation applies identically regardless of which view was used.
- Editing a data type that is used as a child warns that the change affects every consumer of that child.
- A realistic structure (a request with a list of passengers, each with a name, an adult/child/infant type, and a bag count) can be modelled entirely through the registry with no hand-written schema.
- The data types list supports searching and browsing for registries with many entries.

## Out of Scope
- Data type versioning, schema history, or automatic migration — edits are applied in place; past results retain the schema snapshot at the time of execution.
- Visual drag-and-drop schema builder — fields are added through the guided form or the schema source view.
- Automated schema generation from prompts or LLM output — data types are manually defined by administrators.
- Arbitrary or deeply nested structures beyond one child level — no recursive, self-referencing, or multi-level composition.
- Free-form schema libraries, third-party schema registries, or importing schemas from outside the product.
- Pattern-based field validation — unknown schema keywords are not honoured; they are ignored rather than enforced.
- Cascading deletion that automatically removes references — administrators must clear the dependents before deleting a data type.
- A review queue or approval workflow for legacy free-text schemas; the migration path is documented, not worked off as a backlog.

## Dependencies & Constraints
- The data type registry is owned by Control Center and served through its API.
- Agent Runtime reads data type schemas (including the resolved child expansion) for execution-time validation and input checking; this is a read-only dependency.
- The Agent Type form (agent-types feature) depends on the registry to populate its input and output contract selectors and the read-only contract preview.
- Must comply with existing service segregation rules: Control Center owns the registry and all definitions; Agent Runtime consumes them read-only.
- Data type names must be unique within the registry; uniqueness, one-level child references, and same-tenant resolution are enforced where definitions are written.
- Changing what a data type means affects every consumer, so edits must surface which consumers are impacted rather than applying silently.

## Multi-Tenancy Note

Data types are strictly tenant-owned (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)): names are unique per tenant, lookups match the exact session tenant only, and a tenant user can never see or reference another tenant's (or the root tenant's) data types — including as a child reference, which may only target a data type in the same tenant. The legacy tenant-less shared slot was retired — a one-time, idempotent migration adopted existing tenant-less data types into the root tenant. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
