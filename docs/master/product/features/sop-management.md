# SOP Management

## Overview
SOP Management enables the creation and orchestration of Standard Operating Procedures (SOPs) by composing multiple Skills into sequenced, auditable workflows. It now includes AI-assisted workflow authoring so users can generate a first draft from selected steps and a short business description, then review and refine the final workflow before publish.

## Who Uses It
- Enterprise Admins: Compose and manage SOPs, define workflow logic
- AI Workflow Authors: Draft SOP workflows with faster first-pass quality
- AI Agents: Execute SOPs and delegate steps to other agents
- Compliance Auditors: Review SOP definitions and execution history

## What It Does
- Allows composition of SOPs from multiple Skills with defined sequencing
- Supports [decision tools](decision-tools.md) as SOP steps alongside skills and system tools — steps invoking a decision tool receive structured typed answers (values, probabilities, confidence) that downstream steps can act on
- Supports AI-assisted workflow draft generation from selected steps and author-provided descriptions
- Provides preview of final formatted SOP workflow content prior to save or publish
- Supports branching and conditional logic within SOPs
- Enables agent-to-agent delegation for collaborative workflows
- Prevents direct and indirect cyclic delegation paths across SOP and agent delegation chains
- Applies delegation depth and delegated-step boundaries as part of bounded execution governance; depth follows each participating agent type's configured maximum, so a multi-step SOP can extend beyond one delegation level when those agent types allow it
- Keeps SOP instructions fully present in the agent's context — an SOP is a procedure, not a lazily loaded capability
- Provides auditability and management of all SOPs
- SOP creation is also available inline from the Agent Management Panel, which reuses the same create/edit dialogs — with no change to standalone SOP Management behaviour
- SOPs can also be created and updated conversationally through the [Control Center Assistant](control-center-assistant.md), covering the same create/read/update capability set as this module — including the ordered step list (skill invocations and agent delegations) — under the same permission, preview-and-approve, and no-deletion rules

## Key Concepts
- **SOP (Standard Operating Procedure)**: A multi-step, sequenced workflow composed of Skills
- **Workflow Authoring**: Defining business workflow content that guides SOP execution
- **AI-Assisted Drafting**: Generating a first workflow draft that users can edit
- **Workflow Preview**: Reviewing the final formatted SOP content before release
- **Step Sequencing**: Defining the order and logic of steps within an SOP
- **Agent Delegation**: Assigning SOP steps to different agents for execution. Delegation-based human intervention gates (via `human_intervene`) now work reliably inside conversational sessions — when a delegated sub-agent requests human input, the intervention is surfaced in the parent conversation UI
- **Delegation Cycle Prevention**: Blocking recursive delegation patterns that would create runaway execution loops
- **Delegation Boundaries**: Governing maximum delegation depth and delegated-step counts for predictable execution. Depth boundaries are inherited from each participating agent type's configuration, not from a fixed platform rule
- **SOP Auditability**: Tracking and reviewing SOP definitions and runs

## Delegation Guardrails & Default SOP

SOP execution is bounded by guardrail policies so delegation stays predictable and enterprise-safe:

- Detects and blocks direct and indirect cyclic delegation chains, producing clear policy-stop outcomes (distinct from functional failures) for governance and incident triage
- Enforces delegation depth and delegated-step boundaries as part of execution policy; depth follows each participating agent type's configured maximum
- Supports a **Default SOP fallback** for agents without an explicitly assigned SOP, applied consistently across all supported agent input types
- When an agent instruction explicitly references one or more SOP names, only those named SOPs are used for planning and execution context; otherwise the Default SOP is applied as fallback
- Agent types bind SOPs using an ordered-list pattern, letting agent designers curate the set of approved workflows per agent type

## Out of Scope
- Technical workflow engine design details
- Low-level execution runtime implementation mechanics

## Acceptance Criteria
- Admins can create, edit, and manage SOPs from the UI
- SOP create and edit experiences use workflow terminology consistently
- Authors can generate SOP workflow drafts from selected steps and a short description
- Generated workflow text is editable before save
- Authors can preview the final formatted SOP workflow content before save or publish
- Preview clearly shows which configured generation model produced the draft
- If no generation model is configured, generation and preview show a clear user-facing error and authors can continue manual editing
- SOPs can sequence multiple Skills and include branching logic
- Agents can delegate SOP steps to other agents
- Cyclic delegation chains, including indirect recursion, are blocked with clear user-visible policy outcomes
- Delegation depth and delegated-step boundaries are enforced as part of execution governance
- A SOP that delegates through several agents is bounded by the configured maximum depth of whichever participant is delegating, so it can span more than one delegation level when those configurations allow it
- A delegated step's result arrives carrying its declared result type (typed or text), so a downstream step can tell a parseable payload from free text
- All SOP executions are logged and auditable
- SOPs with delegated human intervention steps surface intervention requests in the parent conversation UI when executed conversationally
- Delegation-based intervention gates work reliably at any delegation depth within conversational agent sessions
- SOPs are discoverable and manageable from the UI
- SOP delegation produces clear policy-stop outcomes for governance, distinguishing policy enforcement stops from functional failures
- Direct and indirect cyclic delegation paths are blocked with clear user-visible outcomes
- If an agent instruction references one or more SOP names, only those named SOPs are used; otherwise the Default SOP is applied as fallback, across all supported agent input types

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), SOPs are tenant-owned; permissions are grantable only within the owning tenant and agent-to-agent delegation cannot leave the tenant. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
