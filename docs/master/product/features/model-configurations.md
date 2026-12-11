# Model Configurations

## Overview

Model Configurations centralise all LLM provider metadata — provider type, access address, protected credentials, and the set of enabled models — so that an agent type only has to choose a model by name and never carries provider credentials itself. Administrators manage configurations through the product's management screens; credentials and access addresses are resolved only at the moment an agent actually calls a model.

## Supported Provider Catalogue

Parthenon supports twelve API-key-based LLM providers organised into two families:

### OpenAI-compatible family (9 providers)

These providers are reached the same way as OpenAI, so one supported connection covers them all:

- **OpenAI** — GPT-4o / GPT-4.1 / O-series
- **Azure OpenAI** — deployment-scoped access to OpenAI models
- **LiteLLM proxy** — a gateway that fans out to any LLM
- **Mistral AI** — EU-hosted models
- **Groq** — high-throughput inference
- **Together AI** — open-weights hosting
- **Fireworks AI** — open-weights hosting
- **Perplexity** — search-augmented chat
- **DeepSeek** — open-weights hosting

### Vendor-native family (3 providers)

These providers are reached through their own vendor interface:

- **Anthropic** — Claude
- **Google Gemini**
- **Cohere**

Adding a new API-key-based provider is an engineering-led release activity. The catalogue grows through a single coordinated release — one that makes the provider selectable, listable, and usable in the management screens at once — with no dynamic registration while the platform is running.

## CRUD Lifecycle

Administrators can create, read, update, and delete Model Configurations through the **System → Model Configurations** page. The menu item sits in the System group beside System Config; the module's form-based capability and its permission are unchanged by that placement.

Model Configuration creation is also available inline from the Agent Management Panel, reusing the same create dialog — with no change to standalone Model Configurations behaviour.

| Action | Description |
|---|---|
| **Create** | Select a provider type, give a display name, optionally set an access address, enter an API key, and (optionally) fetch and enable specific models. The API key is protected before storage and never returned in read responses. |
| **Read** | The list page shows every configuration, with a distinct colour-coded provider chip, a credentials-set indicator, and the enabled-model count. |
| **Update** | All fields can be edited. Changing a configuration from one provider type to another is allowed and persists. Leaving the API-key field at the placeholder does not overwrite the existing credential; providing a new value replaces it; clearing the field explicitly clears the credential. |
| **Delete** | A configuration can be deleted only if no Agent Type currently references one of its enabled models. If any Agent Type still uses a model from the configuration, deletion is blocked with a clear error. After deletion, a configuration with the same display name and provider can be re-created. |
| **Disable (vendor-level)** | The vendor-level disable switch cascades to every model under that vendor, blocking agent execution across all referencing agent types. |

## Credential Security

- API keys are protected at rest as tenant secrets: unreadable without the platform protection key, and readable only for the owning tenant and record (see [Secret Protection](secret-protection.md)).
- Credential-derived fields in responses are limited to a configured / not-configured indicator. The stored value is never returned, and a key supplied or replaced on save is never echoed back.
- A base address may not carry embedded credentials; an address that does is rejected or stripped before storage, so no unprotected duplicate of the secret is created.
- The execution service receives a key resolved at call time and never holds raw API keys at rest, consistent with the top-priority architecture rule that agents cannot hold sensitive credentials.

## Fetch Models

Each provider configuration has a "Fetch Models" capability that lists the models available from that vendor:

- **Live listing**: For providers that support it, the capability asks the vendor for its current catalogue and shows the result.
- **Curated static list**: For providers without a live catalogue, a curated list of well-known flagship models, reviewed at release time, is offered instead.
- **Failure degradation**: If the vendor cannot be reached or the API key is invalid, no models are listed and the failure is recorded. The administrator is never blocked from saving the configuration because the model list is unavailable.

## Runtime Resolution

- An Agent Type records a model selection — the name of the model it should use (for example a Gemini 2.5 Pro model).
- When the agent runs, the platform finds which Model Configuration supplies that model and provides the matching access address and credentials to the execution service at that moment.
- The provider family determines how the call is made, without the agent type needing to know.

This means swapping a provider or rotating a credential requires updating only the Model Configuration — no agent type changes are needed.

## Authoring & Optimizer Model Selection

Two workspace-level choices are drawn from this catalogue, separately from any agent type's runtime model:

- **Plan & workflow authoring model** — one approved model per workspace, used for Skill/SOP workflow drafting, implementation-plan generation, and optimization-plan generation.
- **Optimizer model** — an optional per-workspace choice of which approved model powers optimization, used in place of the authoring model when set.

Rules for both:

- Only models enabled in the workspace's own catalogue can be chosen.
- An agent type's runtime model is never used for plan authoring or optimization, and is never derived into these settings by default.
- Choosing a smaller enabled model is allowed; the recommendation of a larger model is advisory.
- If the chosen model is later disabled (at model or vendor level) or removed from the catalogue, the dependent capability becomes **not configured**: plan generation and optimization do not run, the reason is shown where the capability is used, and the administrator is asked to re-select a valid model. A stale saved choice is shown as unavailable rather than silently cleared or substituted.
- Deleting a Model Configuration that an authoring or optimizer selection depends on is blocked like any other reference, with a clear message naming the dependency.

## Business Goals
- Centralize LLM provider metadata so that agent types can choose a model by name alone
- Securely manage API keys with encryption at rest and runtime-only decryption
- Enable credential rotation and provider changes without modifying agent type definitions
- Support a growing catalogue of providers through coordinated platform releases

## User Stories
- As an **administrator**, I want to manage all LLM provider configurations in one place so that I can rotate credentials and add providers without changing agent definitions.
- As an **agent designer**, I want to choose a model by name so that I don't need to know provider-specific endpoints or credentials.
- As a **security administrator**, I want API keys protected at rest and never exposed in API responses so that credential exposure risk is minimized.
- As a **platform operator**, I want to see which models are available for each provider so that I can confirm the platform has access to required LLM capabilities.

## Acceptance Criteria
- Administrators can create, read, update, and delete model configurations
- API keys are protected at rest and never returned in read responses — only their configured state is shown
- A configuration can only be deleted if no agent type references its models
- Agent types choose models by name alone; the correct provider is resolved when the agent runs
- The Fetch Models capability lists the vendor's available models or fails gracefully
- Disabling a vendor cascades to block all models under that vendor
- The workspace's plan-authoring and optimizer models can only be chosen from that workspace's enabled models
- The optimizer model is never taken from an agent type's runtime model unless explicitly chosen for optimization
- Disabling or removing a selected authoring or optimizer model puts plan generation and optimization into a not-configured state with a clear re-select prompt — the selection is never silently substituted

## Out of Scope
- Dynamic/provider-initiated registration of new LLM providers at runtime
- Model performance benchmarking or cost optimization
- Prompt engineering or system instruction authoring — configured on Agent Types, not Model Configurations

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), model configurations are tenant-owned; each tenant manages its own provider credentials and enabled model lists. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
