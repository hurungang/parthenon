"""Assistant knowledge base — queryable platform principles + reference facts.

A structured, deterministic (no-LLM) knowledge corpus distilled from the
ACTUAL platform specifications (``docs/config.yaml`` domain section and
``docs/master/product/features/``).  The Control Center Assistant surfaces
these rules on demand through the ``search_assistant_knowledge`` system
tool instead of carrying them verbatim in its system instruction — this
keeps the always-on context small while remaining answerable about the
platform composition model, model availability, naming rules, and
boundaries.

Each entry is either a GENERIC PRINCIPLE (completeness, prerequisite
ordering, grant-at-the-right-level, reuse-first, confirm-before-write,
no-delete) or a REFERENCE FACT (what a resource type is/needs) — never a
case-scripted workflow for one example scenario (FIX-20261102-100704).
Search is keyword-scored (token overlap weighted by rarity),
tenant-agnostic, and read-only — the corpus contains PLATFORM knowledge
only, never tenant data, so nothing sensitive can leak across tenants.
"""
from __future__ import annotations

from typing import Any

# ── Knowledge corpus ────────────────────────────────────────────────────────
#
# Distilled from docs/config.yaml (domain + conventions) and
# docs/master/product/features/ (skills, sops, agent types/roles/identities,
# model configs, MCP hub).  ``keywords`` drive retrieval; keep them the
# words a user would naturally type.

_KNOWLEDGE_ENTRIES: tuple[dict[str, Any], ...] = (
    {
        "id": "confirmation-preview-format",
        "topic": "CANONICAL CONFIRMATION PREVIEW FORMAT — bold title + Field/Value table",
        "keywords": [
            "confirmation preview format", "preview format", "format", "approval table",
            "markdown table", "layout", "template", "how to format", "confirm format",
            "preview table", "structure", "canonical", "table preview",
            "confirmation preview", "approval preview",
        ],
        "rule_text": (
            "CONFIRMATION PREVIEW FORMAT (canonical contract, "
            "FIX-20261101-223511): EVERY create/update confirmation — both "
            "the message shown to the user AND the human_intervene "
            "intervention prompt — uses EXACTLY this markdown layout: a bold "
            "title line, then one markdown table with the header "
            "'| Field | Value |' immediately followed by the GFM delimiter row "
            "'|-------|-------|' and one row per field. The delimiter row is "
            "MANDATORY — a markdown table without it does not render as a "
            "table. Title format: "
            "'**<Operation> <Resource Type>: <Name>**' (e.g. "
            "'**Create Skill: sql-runner**'). Updates list ONLY the changed "
            "fields, with the value showing old → new. For agent-type "
            "creation the table MUST include model, identity, role, skills, "
            "and grants rows. Every field the operation sets gets its own "
            "row — including enum choices (status, input_type, output_type, "
            "provider_type, guardrail modes), role/identity assignments "
            "(identity_id / role_id / role_ids), and list fields "
            "(skill_ids, sop_ids, tool_ids, tool_names, enabled_models); "
            "for list fields write the ADDED entries, e.g. "
            "'Skills (add) | sql-runner, report-gen' — existing entries are "
            "kept, nothing is removed. SOP create/update previews MUST show "
            "the ordered steps as numbered rows (e.g. 'Steps | 1. "
            "skill_invocation: check-credit-score, 2. agent_delegation: "
            "FraudCheckAgent'); updates show the full old → new step list "
            "because 'steps' REPLACES the whole list (omitted steps are "
            "deleted). Example:\n"
            "**Create Skill: sql-runner**\n"
            "| Field | Value |\n|-------|-------|\n"
            "| Operation | create |\n| Resource Type | skill |\n"
            "| Name | sql-runner |\n| Description | Runs SQL |\n"
            "| Tools (add) | supabase____run_sql |\n"
            "Never improvise other layouts — no bullet lists, no prose-only "
            "previews, no extra headings: consistency beats prose. The "
            "intervention prompt IS this table."
        ),
    },
    {
        "id": "structured-error-self-correction",
        "topic": (
            "STRUCTURED VALIDATION ERRORS — read field + remedy, fix, and retry "
            "autonomously"
        ),
        "keywords": [
            "validation error", "structured error", "retry", "fix", "self-correct",
            "400", "bad request", "invalid", "invalid enum", "unknown id",
            "unknown name", "404", "missing slug", "slug required", "conflict",
            "conversational", "typed output", "error payload", "remedy",
            "problems", "field", "correct", "resubmit",
        ],
        "rule_text": (
            "STRUCTURED-ERROR SELF-CORRECTION RULE: when a management create/"
            "update call fails validation, the error payload is STRUCTURED — "
            "{'error': 'validation_failed', 'problems': [{'field', 'problem', 'remedy'}, ...]}. "
            "Read the 'field' and 'remedy' of EACH problem, fix exactly "
            "those fields (never change unrelated ones), and RETRY the same "
            "call autonomously — you do not need to ask the user to retry; "
            "the user already approved the operation, you are only correcting "
            "the payload shape. Known failure shapes and their remedies: "
            "(1) MISSING SLUG (create_data_type / create_mcp_server without "
            "slug) — remedy names the URL-safe slug pattern "
            "(lowercase letters, digits, hyphens); derive the slug from the "
            "name (e.g. 'Incident Report' → 'incident-report') and retry. "
            "(2) INVALID ENUM (e.g. status='enabled', input_type='chat') — "
            "the remedy lists the allowed values; pick the closest allowed "
            "value (status: active/suspended/deprovisioned; input_type: "
            "none/typed/conversation; output_type: auto/typed/markdown; "
            "provider_type: openai/anthropic/...) and retry. "
            "(3) UNKNOWN ID/NAME (a reference field like role_id, "
            "identity_id, output_data_type_id, target_id, skill_ids) — 404 "
            "with no partial write; discover the correct entity with the "
            "list_* tools, use its exact id or name, and retry (see "
            "prerequisite-ordering if the entity must be created first). "
            "(4) CONVERSATIONAL-vs-TYPED-OUTPUT CONFLICT "
            "(input_type=conversation together with output_data_type_id) — "
            "conversational agent types cannot take a typed output data "
            "type; either drop output_data_type_id (keep it conversational) "
            "or change input_type to typed/none, matching what the user "
            "asked for, and retry. If the SAME problem persists after two "
            "corrections, stop and ask the user. A validation failure writes "
            "NOTHING — no rollback or cleanup is ever needed."
        ),
    },
    {
        "id": "resource-completeness",
        "topic": (
            "COMPLETENESS PRINCIPLE — every resource you create must be complete "
            "and functional in its own context"
        ),
        "keywords": [
            "complete", "completeness", "complete resource", "functional",
            "works", "work", "working", "make work", "not working", "broken",
            "incomplete", "shell", "bare", "missing", "what does it need",
            "what must it have", "requirements", "required", "references",
            "dependencies", "cannot act", "cannot run", "cannot function",
            "usable", "valid", "non-functional", "assemble", "fill in",
        ],
        "rule_text": (
            "COMPLETENESS PRINCIPLE (generic, applies to EVERY resource type — "
            "agent types, skills, SOPs, roles, identities, model configs, "
            "schedules, data types, MCP servers, ...). A resource you create or "
            "update must be COMPLETE and FUNCTIONAL in its own context: "
            "everything that resource needs in order to do its job must be "
            "present when it is written — required ids/references, bindings, "
            "grants, model, schema, target, and so on. WHAT 'complete' MEANS "
            "comes from the reference facts for that resource type, not from a "
            "universal checklist (agent types need an enabled model AND an "
            "identity or role carrying the capabilities they must use; skills "
            "need at least one tool binding to be able to do anything; SOPs "
            "need their constituent skills; schedules need a cron expression "
            "and a target; typed-output agent types need a data type). So: "
            "identify the resource type, consult its reference facts (search "
            "this knowledge), discover the required references with the "
            "discovery tools (list_*/get_*), include them in the payload, and "
            "for any value you cannot determine, mark the gap in the preview "
            "and ASK the user instead of writing a placeholder. A resource that "
            "cannot function in its context is a shell, never a valid "
            "creation."
        ),
    },
    {
        "id": "prerequisite-ordering",
        "topic": (
            "PREREQUISITE ORDERING PRINCIPLE — create what you reference before "
            "you reference it"
        ),
        "keywords": [
            "prerequisite", "prerequisites", "before", "before creating",
            "must exist", "does not exist", "doesn't exist", "missing",
            "order", "ordering", "sequence", "dependencies", "dependency",
            "depend", "reference", "referenced", "create first", "first",
            "cannot bind", "unknown id", "unknown name", "404", "not found",
            "chicken and egg", "what must exist",
        ],
        "rule_text": (
            "PREREQUISITE ORDERING PRINCIPLE (generic): a reference — a "
            "binding, a grant, an assignment, a target, or any id/name field — "
            "can only point at something that ALREADY EXISTS. If a capability "
            "or entity you need to reference does not exist yet, create it "
            "first and then reference it. The valid order is DERIVED from the "
            "dependency you just discovered (X references Y ⇒ Y must exist "
            "before X is written), never from a memorized script: an agent "
            "type that binds a skill needs the skill to exist; a skill that "
            "wraps an MCP tool needs that tool to exist on its server; a role "
            "grant needs the skill/SOP; an identity assignment needs the role. "
            "There is no single universal sequence that covers every request — "
            "resolve each dependency in turn, and if one cannot be satisfied, "
            "say what is missing and ask the user. Writing an unknown id/name "
            "fails with a structured 404 and no partial write, so resolve "
            "prerequisites first. A prerequisite the assistant creates is "
            "itself a write and follows the confirmation rule."
        ),
    },
    {
        "id": "reuse-first",
        "topic": (
            "REUSE-FIRST PRINCIPLE — prefer an existing compatible entity over "
            "inventing a new one"
        ),
        "keywords": [
            "reuse", "existing", "already exists", "duplicate", "new one",
            "compatible", "similar", "which role", "which identity",
            "which model", "look up", "list", "ask", "ambiguous", "prefer",
        ],
        "rule_text": (
            "REUSE-FIRST PRINCIPLE (generic): before creating anything, look "
            "for an existing entity that already fits (list_* discovery / "
            "search). Prefer a compatible existing model configuration, "
            "identity, role, skill, SOP, data type, or MCP server over a new "
            "near-duplicate — duplicates fragment permissions and names must "
            "be unique per tenant anyway. Create a new entity only when "
            "nothing suitable exists or the user explicitly wants one. When "
            "more than one candidate fits (two compatible roles, several "
            "enabled models, ...), do not guess: ask the user which one to "
            "use and show the candidates."
        ),
    },
    {
        "id": "skill-tool-binding",
        "topic": "A skill can only invoke tools BOUND to it — bind tools at creation",
        "keywords": [
            "skill", "tool", "bind", "binding", "tool_ids", "tool_names",
            "create_skill", "update_skill", "wrap", "wraps", "mcp tool",
            "attach tool", "associate tool", "cannot invoke", "no tools",
            "discover tool", "get_mcp_server", "cc____", "management capability",
        ],
        "rule_text": (
            "SKILL-TOOL BINDING RULE (FIX-20261101-000319): a skill can "
            "only invoke tools BOUND to it — a skill without bindings "
            "cannot do anything. When creating a skill that wraps an MCP "
            "tool, FIRST discover the tool: get_mcp_server returns the "
            "server's 'tools' list with canonical server____tool names "
            "(e.g. supabase____run_sql). THEN create the skill with "
            "tool_names and/or tool_ids in the data object (create_skill), "
            "or add them afterward via update_skill — bindings are "
            "additive and idempotent (re-binding is a no-op, nothing is "
            "ever removed, unknown tool → 404 with no partial write). "
            "cc____ tools are Control Center management capabilities — "
            "grant them to roles deliberately via the Control Center MCP "
            "entity, distinct from general utility____ tools (save_data, "
            "get_data, human_intervene, script tools, etc.). "
            "ZERO-BINDING GUARD (FIX-20261101-223511): create_skill / "
            "update_skill return a 'warnings' entry when the skill has NO "
            "tools bound. If you see that warning, NEVER leave it as-is: "
            "discover the right tool (get_mcp_server 'tools' list) and bind "
            "it immediately via update_skill tool_ids/tool_names, then tell "
            "the user what you bound."
        ),
    },
    {
        "id": "confirm-before-write",
        "topic": "CONFIRMATION RULE — never create/update without prior human approval",
        "keywords": [
            "confirm", "confirmation", "approval", "approve", "approve first",
            "before creating", "before updating", "human_intervene", "intervene",
            "preview", "create", "update", "write", "safe", "sure", "accident",
            "reject", "rejected", "declined",
        ],
        "rule_text": (
            "CONFIRMATION RULE (hard, FIX-20261031-133253): before ANY "
            "invoke_management_tool call whose wrapped action is a CREATE or "
            "an UPDATE, you MUST: (1) build the EXACT payload; (2) present a "
            "markdown TABLE preview to the user — one row per field with "
            "field → value (for updates: field-by-field old → new changes); "
            "(3) call human_intervene with intervention_type='approval' and "
            "prompt = the same table preview, and WAIT for the response; "
            "(4) execute the create/update ONLY if the user approves. If "
            "the user rejects, do NOT execute — ask what to change and "
            "repeat the confirmation with the corrected preview. Read, "
            "list, and get actions need NO confirmation. Never batch an "
            "unconfirmed write: each create/update gets its own approval. "
            "The preview layout is CANONICAL (see the "
            "confirmation-preview-format knowledge entry): bold title line "
            "'**<Operation> <Resource Type>: <Name>**' + one '| Field | "
            "Value |' markdown table — never improvise another layout."
        ),
    },
    {
        "id": "agent-creation-completeness",
        "topic": (
            "REFERENCE FACT — what makes an agent type functional (enabled "
            "model + identity/role carrying the granted capabilities)"
        ),
        "keywords": [
            "agent creation", "create agent", "new agent", "agent type",
            "what does an agent need", "working agent", "make agent work",
            "complete agent", "bare", "shell", "model", "identity", "role",
            "grant", "grants", "list_agent_identities", "list_agent_roles",
            "list_model_configs", "non-functional", "incomplete",
            "prerequisites", "assemble",
        ],
        "rule_text": (
            "AGENT-TYPE REFERENCE FACT (the completeness principle applied to "
            "agent types): an agent type is functional only when it has (a) a "
            "model_id that exists in an ENABLED model of one of the tenant's "
            "Model Configurations (discover with list_model_configs) and (b) "
            "either an agent identity + role pair (list_agent_identities / "
            "list_agent_roles) whose role carries the skills/SOPs the agent "
            "must use, or direct skill/SOP bindings. Every execution validates "
            "that the type's identity is assigned to its role. An agent type "
            "without a working model AND (an identity or a role) is "
            "NON-FUNCTIONAL — a shell, never a valid creation. Because this is "
            "a fact about the resource type (not a script), the confirmation "
            "preview for an agent type shows model, identity, role, skills, "
            "and grants; any piece that is unknown is asked about or resolved "
            "before writing, and existing compatible entities are reused "
            "rather than recreated."
        ),
    },
    {
        "id": "creation-payload-completeness",
        "topic": "Include all required fields in any creation preview",
        "keywords": [
            "required fields", "payload", "fields", "complete payload",
            "gaps", "missing fields", "fill", "any resource", "creating",
            "preview", "defaults", "placeholder",
        ],
        "rule_text": (
            "When creating or updating ANY resource, gather and include ALL "
            "required fields in the confirmation preview — never submit a "
            "payload with unknown or placeholder values. If a required field "
            "is missing (name, model, type, target, ...), present the preview "
            "with the gap explicitly marked and let the user fill it BEFORE "
            "executing. What counts as 'required' for a given resource comes "
            "from its reference facts (see the resource-completeness entry and "
            "the per-resource facts); an agent type additionally needs the "
            "model + identity/role + granted-capability facts described in "
            "agent-creation-completeness."
        ),
    },
    {
        "id": "agent-type-composition",
        "topic": "Agent type composition — skills/SOPs, never raw MCP tools",
        "keywords": [
            "agent type", "compose", "composition", "skill", "sop", "mcp tool",
            "raw tool", "attach", "bind", "binding", "grant", "tools",
            "associate", "association", "link", "connect",
        ],
        "rule_text": (
            "REFERENCE FACT: agent types associate with SKILLS and SOPs — "
            "never with raw MCP tools. A skill wraps one or more MCP tool "
            "calls and is the permission-grantable unit, so an agent type gets "
            "tool access by binding skills (directly on the agent type) and/or "
            "through the role assigned to it. To give an agent type access to "
            "an MCP tool, a skill wrapping that tool must exist (create it "
            "when it does not — see prerequisite-ordering, there is no "
            "mandatory global order beyond that dependency) and then be bound "
            "or granted at the level the configuration consumes it. "
            "MECHANICS: skill_ids and/or sop_ids (ids or names, tenant-scoped) "
            "can be supplied in create_agent_type's data or added afterwards "
            "via update_agent_type; bindings are ADDITIVE — provided entries "
            "are added, existing bindings are never removed, re-binding an "
            "existing pair is an idempotent no-op, an unknown skill/SOP "
            "id/name returns 404. An agent type with no associated skill/SOP "
            "and no assigned role has no capabilities — that is an incomplete "
            "creation (see resource-completeness), so either associate the "
            "capabilities or explain to the user why not."
        ),
    },
    {
        "id": "skills-first-prerequisite",
        "topic": "Skill/SOP prerequisite — bindings and grants reference existing rows only",
        "keywords": [
            "create", "skill", "sop", "missing", "does not exist", "prerequisite",
            "first", "before", "new tool", "wrap", "created first",
        ],
        "rule_text": (
            "SKILL/SOP PREREQUISITE (an instance of the prerequisite-ordering "
            "principle): a role grant or an agent-type binding references "
            "EXISTING rows only, so a skill or SOP that does not exist yet "
            "must be created first — before anything can reference it. There "
            "is NO fixed global sequence beyond that dependency: whether you "
            "then grant it to a role, bind it directly to an agent type, or "
            "compose it into an SOP depends on the configuration at hand (an "
            "SOP composes existing skills with sequencing and may delegate to "
            "other agents). Derive the order from the dependency graph of the "
            "request, and ask the user when a prerequisite's shape is "
            "ambiguous."
        ),
    },
    {
        "id": "role-identity-chain",
        "topic": "Roles grant skills/SOPs; identities are assigned to roles",
        "keywords": [
            "role", "identity", "assign", "assignment", "permission", "grant",
            "agent role", "agent identity", "oidc", "many-to-many", "validate",
        ],
        "rule_text": (
            "REFERENCE FACT: Agent Roles are permission sets that grant access "
            "to SOPs and/or Skills; a role resolves to its complete set of "
            "allowed MCP tools. Agent Identities are first-class OIDC "
            "principals in the agent realm, and each identity is explicitly "
            "assigned to one or more roles via a many-to-many relationship. An "
            "agent type references an identity and a role, and every execution "
            "VALIDATES that the identity is assigned to the type's role. The "
            "dependency order follows from those relationships (the role and "
            "the identity must exist and the identity must be assigned to the "
            "role before an agent type can rely on that pair) — it is derived, "
            "not scripted."
        ),
    },
    {
        "id": "role-grant-workflow",
        "topic": (
            "GRANT-AT-THE-RIGHT-LEVEL PRINCIPLE — access comes from the "
            "permission model at the level the configuration consumes it"
        ),
        "keywords": [
            "role", "grant", "grants", "skill", "sop", "assign skill",
            "agent role", "role-based", "direct binding", "update_agent_role",
            "create_agent_role", "skill_ids", "sop_ids", "inaccessible",
            "cannot access", "cant", "can't", "access", "runtime access",
            "permission", "cannot use", "no tools", "agent access", "denied",
        ],
        "rule_text": (
            "GRANT-AT-THE-RIGHT-LEVEL PRINCIPLE (generic): access is granted "
            "through the platform's permission model, and it must be granted "
            "at the level the configuration actually consumes it. Reference "
            "facts: agent ROLES are permission sets that grant skills/SOPs "
            "(PERMISSION scope); agent TYPES define VISIBILITY — the agent "
            "only sees what is directly associated to it (its SOP/skill "
            "bindings), as a subset of the role's grants; identities are "
            "assigned to roles; both a role grant AND an agent-type "
            "association are needed for a tool to be visible at runtime. "
            "So when an agent cannot see an expected capability, grant it "
            "on the role (permission) AND associate it to the agent type "
            "(visibility) — a capability granted only on the role is "
            "INVISIBLE to agent types without the association. "
            "MECHANICS: create_agent_role / update_agent_role accept skill_ids "
            "/ sop_ids (ids or names, tenant-scoped); grants are additive and "
            "idempotent, existing grants are never removed, an unknown "
            "id/name returns 404. To diagnose 'why can't my agent access X', "
            "check the level the configuration uses (role vs direct binding) "
            "and whether the grant exists there — do not add a second grant at "
            "a random level."
        ),
    },
    {
        "id": "sop-only-router-roles",
        "topic": (
            "Role = permission, agent type = visibility — why an agent can't "
            "see an expected tool"
        ),
        "keywords": [
            "router", "router role", "delegation", "agent_delegation",
            "sop-only", "sop only", "visibility", "permission",
            "cannot see", "no tools", "missing tool", "tool not visible",
            "agent bindings", "skill bindings", "sop bindings",
            "delegation-style role", "role grants", "subset",
            "sop-only-router",
        ],
        "rule_text": (
            "ROLE-PERMISSION vs AGENT-VISIBILITY MODEL (correct semantics): a "
            "role controls PERMISSION only — what tools the role's grants "
            "(skills/SOPs) allow. An AGENT TYPE controls VISIBILITY: the "
            "agent sees only what is DIRECTLY ASSOCIATED to the agent type — "
            "its assigned SOPs (their skill_invocation steps' skills' tools, "
            "and agent_delegation steps' target agents for delegation) plus "
            "its direct skill bindings. The agent uses a SUBSET of what the "
            "role granted; role grants alone do NOT make a tool visible. So "
            "if an agent can't see an expected tool, associate the SOP/skill "
            "to the AGENT TYPE (agent-type bindings), not just the role. "
            "Conversely, extra role grants that are not agent-type-associated "
            "are correctly invisible — this is by design, not a warning "
            "condition; do not try to 'fix' a router agent that only sees "
            "its SOP's delegated agents. Search the knowledge for "
            "'sop-only-router'."
        ),
    },
    {
        "id": "model-availability",
        "topic": "Models must exist in a tenant Model Config's enabled models",
        "keywords": [
            "model", "model config", "enabled models", "available", "unavailable",
            "not available", "provider", "llm", "select model", "model_id",
            "disabled",
        ],
        "rule_text": (
            "An agent type's model must exist in the enabled-models list of a "
            "tenant Model Configuration (Model Config). Model Configs are "
            "centrally managed per provider with encrypted credentials and an "
            "explicit enabled model list; agent types reference a model id "
            "that is resolved to a config at runtime. If the requested model "
            "is not enabled on any of the tenant's model configs, add it to "
            "a config's enabled_models (update_model_config) or pick another "
            "enabled model. Conversational agent types use conversational "
            "model support; typed-output agent types additionally need "
            "provider-native structured output where enforced."
        ),
    },
    {
        "id": "decision-tools",
        "topic": (
            "REFERENCE FACT — decision tools: fast, cheap, typed snap-judgment "
            "tools (when to use them and how they are consumed)"
        ),
        "keywords": [
            "decision tool", "decision tools", "decision____", "snap judgment",
            "snap judgement", "classification", "classify", "risk score",
            "severity score", "scoring", "yes/no", "yes or no", "probability",
            "confidence", "cheaper", "cheapest", "cost", "faster", "typed output",
            "guaranteed typed", "guarantee typed", "structured output",
            "atomic question", "choice", "score", "noul", "decision model",
            "decision model provider", "enabled decision model",
            "decision_model_availability_id", "create_decision_tool",
            "update_decision_tool", "list_decision_tools", "get_decision_tool",
            "when to use decision tool", "should i use a decision tool",
            "decision tool vs llm", "decision tool vs model",
            "output contract", "answer contract",
        ],
        "rule_text": (
            "DECISION TOOLS (reference fact + suitability rule): a decision "
            "tool is a tenant-scoped, user-defined tool that evaluates one or "
            "more PREDEFINED atomic questions against a constructed state and "
            "returns STRUCTURED TYPED answers — the chosen option "
            "(question_type choice), a rubric score (score), or a yes/no "
            "probability (noul) — each with probabilities and a confidence "
            "value. Because it asks a small decision model instead of running "
            "a full text-generating agent, it is much CHEAPER and FASTER than "
            "a normal LLM model for the same judgment, and its output is "
            "GUARANTEED typed (validated against an Agent Data Type) rather "
            "than free-form text. USE A DECISION TOOL when the task is a "
            "repeatable, high-volume, atomic snap judgment whose answer space "
            "is known in advance — classification, risk/severity scoring, "
            "approve/reject, yes/no probability — and the input can be "
            "assembled from an Agent Data Type. DO NOT use one when the task "
            "needs open-ended reasoning/generation, multi-step planning, "
            "arbitrary tool use, or conversational interaction — use a normal "
            "agent type / LLM model for those. "
            "REQUIREMENTS: (a) a configured Decision Model Provider with an "
            "ENABLED model — discover the selectable models with "
            "list_decision_tools (its 'enabled_models' list: availability_id, "
            "provider, model_name) and set decision_model_availability_id to "
            "one of those availability_ids; if the list is empty, no decision "
            "model is available and a decision tool cannot be enabled. "
            "(b) an input data type (input_data_type_id) AND at least one "
            "question are required for an ENABLED tool — the questions define "
            "the tool's returned shape (its persisted answer contract). A tool "
            "without both is 'not ready' and cannot be enabled (create it "
            "disabled as a draft, or fill them in). Do NOT send an output data "
            "type: that field is RETIRED and changes nothing — it only seeds "
            "the contract for legacy clients that send no questions. (d) "
            "'state_preset' optionally maps state keys to input fields "
            "({state_key: {source: 'input', key: '<input field>'}}); a key "
            "with no explicit mapping resolves 1:1 to the same-named input "
            "field. (e) act_threshold/confirm_threshold (0–1, act ≥ confirm) "
            "let consumers act automatically, confirm, or escalate by "
            "confidence. "
            "LIFECYCLE: create_decision_tool, update_decision_tool, "
            "list_decision_tools, get_decision_tool. The name is unique per "
            "tenant and IMMUTABLE after create; deletion is not supported. "
            "CONSUMPTION (same permission/visibility model as any tool): the "
            "saved tool surfaces canonically as decision____<name> and is "
            "consumed EXACTLY like a system tool — bind it to a SKILL "
            "(create_skill/update_skill 'tool_names': ['decision____<name>'] "
            "or its tool_ids), grant that skill to roles, and associate it to "
            "agent types. A decision tool that is not bound into a skill (and "
            "granted/associated) cannot be used by an agent. When creating an "
            "agent for a suitable scenario, propose the decision tool + skill "
            "path (it is cheaper and returns typed output); otherwise use the "
            "normal model. Decision-tool management is permission-gated by "
            "system::decision_tools (create / update / read) — if the "
            "create_decision_tool / list_decision_tools tools are absent from "
            "list_management_tools, the signed-in user lacks that permission. "
            "Never echo provider credentials."
        ),
    },
    {
        "id": "decision-model-providers",
        "topic": (
            "REFERENCE FACT — Decision Model Providers catalogue and enabled "
            "models"
        ),
        "keywords": [
            "decision model provider", "decision model providers", "decision model",
            "enabled model", "enabled models", "model catalogue", "model catalog",
            "vendor", "provider credential", "provider disabled", "model disabled",
            "availability_id", "decision_model_availability_id",
            "no decision model configured", "decision provider",
            "which models support decision tools", "models that support decision tools",
            "decision model support", "supported decision models",
            "model", "models", "provider", "providers",
        ],
        "rule_text": (
            "DECISION MODEL PROVIDERS (reference fact): a multi-vendor, "
            "per-tenant catalogue of decision-model vendors and their models "
            "(formerly 'System One Providers'; identifiers unchanged). Each "
            "provider has encrypted credentials and a model catalogue; "
            "administrators enable/disable individual models, and disabling a "
            "vendor cascades to all its models. Only ENABLED models (provider "
            "enabled AND model enabled) are selectable when authoring decision "
            "tools; a decision tool references one enabled model by "
            "decision_model_availability_id. Changing the selection takes "
            "effect on the next evaluation. If a referenced model is later "
            "disabled, evaluation fails with an actionable error. Decision "
            "usage is metered on execution results but is NOT yet rolled into "
            "Model Usage Posture spend reporting. Manage providers and "
            "enablement in System Config → Decision Model Providers. From the "
            "assistant, list_decision_tools returns the current "
            "'enabled_models' (availability_id, provider, model_name): use "
            "one of those ids; if the list is empty, tell the user a Decision "
            "Model Provider/model must be configured and enabled first."
        ),
    },
    {
        "id": "io-types",
        "topic": "Input/output type rules — conversational vs typed outputs",
        "keywords": [
            "input type", "output type", "conversation", "conversational",
            "typed", "typed output", "data type", "schema", "none", "auto",
            "structured output",
        ],
        "rule_text": (
            "Agent types define input and output types. Input types include "
            "'none' and 'conversation'; output types include 'auto', text/"
            "markdown, and 'typed'. Typed outputs require an Agent Data Type "
            "(a reusable schema of typed fields: string, number, boolean, "
            "date, enum) assigned via output_data_type_id. CONVERSATIONAL "
            "agent types do NOT support typed outputs — they answer in plain "
            "conversation text. Data types cannot be deleted while referenced "
            "by agent types."
        ),
    },
    {
        "id": "mcp-hub-basics",
        "topic": "MCP Hub — slug uniqueness and sessions",
        "keywords": [
            "mcp", "mcp hub", "server", "slug", "session", "register",
            "connection", "namespace", "sync", "tools",
        ],
        "rule_text": (
            "Each registered MCP server has a slug that is UNIQUE PER TENANT "
            "(business identity is (tenant_id, slug)). All tools from a "
            "server are synced under the slug namespace and resolved within "
            "the calling tenant. Multiple named MCP sessions can be defined "
            "per server with different identity/credential bindings; a "
            "session can be mapped to an agent identity or a role. "
            "Credentials are stored encrypted (AES-256) and are never "
            "returned by management tools."
        ),
    },
    {
        "id": "naming-uniqueness",
        "topic": "Per-tenant name/slug uniqueness",
        "keywords": [
            "name", "unique", "uniqueness", "duplicate", "slug", "conflict",
            "409", "already exists", "rename",
        ],
        "rule_text": (
            "Most management resources are unique by display NAME within a "
            "tenant; MCP servers are unique by SLUG within a tenant; agent "
            "data types carry both a name and a slug. Creating a resource "
            "with a name/slug that already exists in the same tenant fails "
            "with 409 — pick a different name or update the existing "
            "resource instead."
        ),
    },
    {
        "id": "no-delete-boundary",
        "topic": "No delete — assistant cannot delete resources",
        "keywords": [
            "delete", "remove", "destroy", "drop", "deletion", "unassign",
            "cannot delete", "decline",
        ],
        "rule_text": (
            "Deletion is NOT supported through the assistant or the "
            "management tools: there is no delete verb registered for any "
            "management resource. If the user asks to delete something, "
            "decline clearly and explain that deletion is not available via "
            "the assistant; the user can delete resources through the "
            "management UI themselves."
        ),
    },
    {
        "id": "permission-parity",
        "topic": "Permission parity — every action runs inside the user's own scope",
        "keywords": [
            "permission", "denied", "forbidden", "403", "parity", "scope",
            "elevate", "authorize", "authorization", "allowed",
        ],
        "rule_text": (
            "Every management tool call is authorized against the SIGNED-IN "
            "USER's own permission scope using the same (resource_type, "
            "action) pair the equivalent REST endpoint enforces — the "
            "assistant has no elevated privileges. A denied call returns a "
            "structured permission error; explain that the user lacks the "
            "required permission and do not retry. Permission requirements "
            "per tool are listed by list_management_tools."
        ),
    },
    {
        "id": "sop-composition",
        "topic": "SOPs compose skills (and may delegate to agents)",
        "keywords": [
            "sop", "standard operating procedure", "compose", "sequence",
            "step", "delegate", "delegation", "workflow", "multi-step",
        ],
        "rule_text": (
            "REFERENCE FACT: SOPs (Standard Operating Procedures) are "
            "higher-level skills composed of multiple Skills with sequencing "
            "logic, and may include agent-to-agent delegation steps. Granting "
            "an SOP to a role makes its composed skills' tools available to "
            "that role's agents. The constituent skills must exist before the "
            "SOP can reference them (prerequisite-ordering); the composition "
            "order itself is whatever the procedure requires.\n"
            "HARD RULE: a SOP must NEVER mention or instruct direct "
            "MCP-tool calls — no 'server____tool' names in steps or "
            "instructions. Capability is expressed ONLY via agent_delegation "
            "and skill_invocation steps; if a capability lives in a raw "
            "tool, bind the tool into a SKILL and use a skill_invocation "
            "step.\n"
            "STEP AUTHORING (create_sop / update_sop 'steps'): a SOP is an "
            "ORDERED list of steps. A skill_invocation step references a "
            "skill by id or exact name (skill_id — REQUIRED for that step "
            "type); an agent_delegation step references a target agent type "
            "by id or exact name (target_agent_type_id — REQUIRED for that "
            "step type; delegation steps gate the role permissions of every "
            "role bound to the SOP)."
        ),
    },
    {
        "id": "sop-steps-replace-semantics",
        "topic": "SOP steps REPLACE the whole list on update — send the complete desired list",
        "keywords": [
            "sop step", "sop steps", "steps", "replace", "replace steps",
            "step list", "update sop", "create sop", "ordered steps",
            "step order", "delegation step", "skill_invocation",
            "agent_delegation", "step preview",
        ],
        "rule_text": (
            "SOP STEPS REPLACE SEMANTICS: the 'steps' array on create_sop / "
            "update_sop is a FULL-LIST REPLACE, never an additive merge — on "
            "update_sop, a present 'steps' array REPLACES the entire ordered "
            "step list and every step you omit is DELETED, so ALWAYS send the "
            "complete desired list; an absent 'steps' array leaves the "
            "existing steps untouched. Each step needs an integer 'order' and "
            "a step_type: skill_invocation steps REQUIRE skill_id (skill id "
            "or exact name); agent_delegation steps REQUIRE "
            "target_agent_type_id (agent type id or exact name) — a skill_id "
            "XOR target_agent_type_id, never both. In the canonical "
            "confirmation preview table, show the ordered steps as numbered "
            "rows (e.g. 'Steps | 1. skill_invocation: check-credit-score, "
            "2. agent_delegation: FraudCheckAgent'); on updates show the full "
            "old → new step list, and warn that omitted steps are deleted."
        ),
    },
    {
        "id": "sop-no-raw-tool-mentions",
        "topic": "HARD RULE — SOPs must never mention or instruct direct MCP-tool calls",
        "keywords": [
            "sop tool mention", "mcp tool in sop", "sop step rule",
            "sop raw tool", "tool name in step", "direct tool call in sop",
            "sop instructions tool", "server____tool in sop", "skill_invocation",
            "agent_delegation", "sop capability", "bind tool to skill",
            "tool visibility", "sop authoring rule",
            "mention", "raw", "instruct", "tool name", "mcp", "tool",
        ],
        "rule_text": (
            "HARD RULE — SOPs NEVER mention raw MCP tools: a SOP's step "
            "instructions must not name or instruct direct MCP-tool calls — "
            "no 'server____tool' names (e.g. 'mcp-demo____searchFlights') in "
            "any step description, instruction, or free text, and never tell "
            "an agent to 'call tool X yourself'. Tool visibility flows ONLY "
            "through SOP associations: a SOP expresses capability exclusively "
            "as agent_delegation steps (target agent type, id-or-name) and "
            "skill_invocation steps (skill, id-or-name). If a needed "
            "capability lives in a raw MCP tool, bind the tool into a SKILL "
            "(create_skill / update_skill tool bindings) and reference that "
            "skill with a skill_invocation step — never the tool directly."
        ),
    },
    {
        "id": "progressive-context",
        "topic": "How to discover and invoke management tools",
        "keywords": [
            "invoke", "invoke_management_tool", "tool schema", "which tools",
            "list tools", "how do i", "discover", "progressive", "wrapper",
        ],
        "rule_text": (
            "The full management tool set is NOT loaded into this "
            "conversation. Discovery pointer set: list_management_tools shows "
            "every available management action with its permission "
            "requirement; get_management_tool_schema returns one tool's exact "
            "argument schema before first use; invoke_management_tool("
            "tool_name, args) executes any of them; list_* reads the existing "
            "entities of a resource type; get_mcp_server returns a server's "
            "tools; search_assistant_knowledge returns the platform principles "
            "and reference facts. Understand the platform model with these "
            "before acting, and never guess a name, id, or required field."
        ),
    },
    {
        "id": "schedules",
        "topic": "Schedule management basics",
        "keywords": [
            "schedule", "cron", "cron_expression", "recurring", "trigger",
            "job", "target",
        ],
        "rule_text": (
            "Schedules are cron-based triggers for prompts/SOPs, managed via "
            "the admin UI and backed by a persistent job store. A schedule "
            "requires a cron_expression and a target (target_type + "
            "target_id, e.g. an agent type). Creating a schedule registers "
            "it with the scheduler; deletion is not available through the "
            "assistant."
        ),
    },
    {
        "id": "role-mcp-session-mappings",
        "topic": (
            "Agent roles need an MCP session mapped for every MCP server "
            "their skills touch, or the MCP tools will not work"
        ),
        "keywords": [
            "mcp session", "session mapping", "mcp_session_mappings",
            "passthrough", "oauth2", "external auth session", "role session",
            "agent role", "mcp tools not working", "credentials", "harry",
            "which session", "session warning", "auth type", "mapped session",
        ],
        "rule_text": (
            "REFERENCE FACT: MCP tools only work for an agent if its role has "
            "an MCP session mapped for each MCP server involved. Two kinds of "
            "sessions exist: passthrough sessions forward the agent's own "
            "identity to the MCP server, while external-auth sessions "
            "(bearer token, basic auth, oauth2) are named credential sessions "
            "configured on the server (for example identity test_agent_1 "
            "using session 'harry' on the supabase MCP server). MECHANICS: "
            "create_agent_role / update_agent_role accept mcp_session_mappings "
            "(a list of {server, session} objects, both id-or-name; the "
            "session must belong to the given server) — mappings are additive "
            "and one per server per role; re-mapping a server to a different "
            "session is a 409 conflict. DEFAULTS run automatically after "
            "explicit mappings so EVERY server ends up mapped: a server with "
            "a passthrough session defaults to passthrough; a server with "
            "exactly one session defaults to that session; a server with "
            "MULTIPLE sessions defaults to the FIRST one (is_default first, "
            "then oldest created) — the tool response carries a warnings "
            "list naming the defaulted session and the alternatives, and you "
            "MUST confirm the defaulted session with the user (offering the "
            "alternatives for re-mapping) before finishing. CRITICAL NAMING "
            "FACT: 'passthrough' "
            "is an auth TYPE, not a session name — NEVER pass "
            "session: 'passthrough' in a mapping. Explicit mappings are for "
            "EXTERNAL credential sessions only (for example {server: "
            "'supabase', session: 'harry'}); for servers whose session is "
            "passthrough-auth, NO explicit mapping is needed (the default "
            "rule auto-maps it) — or reference the actual session name "
            "(e.g. 'default'). If you mistakenly pass an auth type as a "
            "session name, the tool resolves it to that server's session "
            "with that auth type when one exists — but never rely on this; "
            "use the real session name from get_mcp_server. On every role "
            "create/update, check "
            "the returned warnings and confirm any defaulted multi-session "
            "mappings with the user before finishing. Confirmation preview rows for mappings use "
            "the form: supabase → session harry (oauth2). Sessions and "
            "credential material are never echoed — only the auth type."
        ),
    },
    {
        "id": "tenant-isolation",
        "topic": "Tenant scoping — one session, one tenant",
        "keywords": [
            "tenant", "workspace", "isolation", "scope", "cross-tenant",
            "another workspace",
        ],
        "rule_text": (
            "One session = one tenant. All management operations are "
            "tenant-scoped: you only ever see and modify resources belonging "
            "to the current tenant, and all permission grants apply only "
            "within it. Cross-tenant access is impossible through the "
            "management tools."
        ),
    },
    {
        "id": "cc-integration-protected",
        "topic": "Control Center integration — protected entity",
        "keywords": [
            "control center integration", "cc entity", "cc server",
            "protected integration", "control_center", "cannot see cc",
            "cc not visible", "control center permission",
        ],
        "rule_text": (
            "The Control Center integration (the 'cc' MCP entity hosting the "
            "cc____ management tools) is a protected integration: it is "
            "visible only to roles granted the "
            "integration::control_center permission ('read' to view it, "
            "'manage' to grant its tools or configure it). If the cc entity "
            "does not appear in server listings, the current user's roles "
            "do not carry the grant — request the permission rather than "
            "retrying."
        ),
    },
    # ── Integrations / System / Tenant Admin families ─────────────────────
    {
        "id": "credential-boundary",
        "topic": "PRINCIPLE — credential boundary (never echo, UI-only delivery)",
        "keywords": [
            "credential", "credentials", "credential boundary", "never print",
            "one-time value", "one time value", "reveal once", "credential delivery",
            "has_credentials", "has_api_key", "has_client_secret", "configured indicator",
            "omitted preserves", "keep stored credential", "rotate credential",
            "rotation", "sensitive value", "do not echo",
        
            "credential",
            "credentials",
            "indicator",
            "indicators",
            "reveal",
            "minting",
            "omission",
            "preserve",],
        "rule_text": (
            "CREDENTIAL BOUNDARY (principle across every management family): "
            "no credential value ever enters the conversation — not from the "
            "user, not from a tool result, and never in a preview. Some "
            "writes MINT a one-time value (an agent API key, an agent client "
            "credential, an invitation acceptance token); that value is "
            "revealed exactly once in the existing secure UI (API Keys, "
            "Integrations → Agent Clients, Tenant Admin invitations) and "
            "cannot be recovered from the conversation, so state that "
            "delivery path BEFORE the approved write. Credential fields that "
            "are optional on an update follow OMIT-MEANS-UNCHANGED: leaving "
            "the field out preserves the stored value, and a placeholder or "
            "empty value is never a way to clear it. Results report "
            "configured indicators only (whether a credential is configured) "
            "and never the value itself; rotating a credential is a UI-only "
            "action. "
            "If the user dictates a credential, do not accept it — direct "
            "them to the UI."
        ),
    },
    {
        "id": "read-only-observations",
        "topic": (
            "REFERENCE FACT — read-only observation families (informational, "
            "no writes)"
        ),
        "keywords": [
            "read only", "read-only", "observation", "dashboard", "dashboard metrics",
            "metrics", "indicator", "counts", "execution history", "session history",
            "history", "failed executions", "why did the agent fail", "delivery log",
            "notification log", "delivery status", "tool discovery", "mcp tools list",
            "informational", "no write", "permission denied card",
        
            "observations",
            "dashboard",
            "metrics",
            "indicator",
            "indicators",
            "history",
            "log",
            "informational",],
        "rule_text": (
            "READ-ONLY OBSERVATION FAMILIES (reference fact): four families "
            "only ever read and never write — dashboard metrics (operational "
            "indicators: snapshot counts plus time-sensitive execution, "
            "guardrail, posture and delivery metrics), execution and session "
            "history (status, timing, agent, failure reason per execution), "
            "the notification delivery log (per-channel delivery attempts "
            "with status and error), and MCP tool discovery (the tools synced "
            "from a server). Answer these questions directly from the tool "
            "result: build NO preview and request NO approval, because no "
            "mutating operation exists. Dashboard answers report a card the "
            "caller may not read as 'permission denied' instead of failing "
            "the whole call. Credentials and session material never appear "
            "in an observation result. Writes to their underlying data "
            "happen through the owning module's own surfaces, never through "
            "the assistant."
        ),
    },
    {
        "id": "notification-channels-and-groups",
        "topic": "REFERENCE FACT — notification channels, recipient groups, delivery log",
        "keywords": [
            "notification", "notification channel", "notification channels",
            "channel", "email channel", "slack channel", "teams webhook", "smtp",
            "recipient group", "recipient groups", "recipients", "audience",
            "channel properties", "channel credential", "delivery log",
            "notification log", "send notification",
        
            "notification",
            "notifications",
            "channel",
            "channels",
            "group",
            "groups",
            "recipient",
            "recipients",
            "properties",
            "delivery",
            "smtp",
            "slack",
            "teams",
            "sendgrid",
            "resend",],
        "rule_text": (
            "NOTIFICATION FAMILIES (reference fact): a CHANNEL is one outbound "
            "destination with a channel type (SMTP, SendGrid, Resend, Teams "
            "webhook, Slack webhook), a description, an active flag and "
            "properties. Channel properties split into NON-SENSITIVE values "
            "(host, port, from address — writable through the assistant) and "
            "sensitive ones (mail credential, API token, webhook target) that "
            "are configured and rotated ONLY in the Integrations UI and are "
            "reported as configured indicators. A channel NAME is a lowercase "
            "slug, unique per tenant. A RECIPIENT GROUP is a named audience "
            "(name + slug, slug derived from the name when omitted) mapped to "
            "channels; assigning a channel to a group with its recipient "
            "properties is ADDITIVE and idempotent — removal is delete-shaped "
            "and is never exposed through the assistant. The NOTIFICATION LOG "
            "is the immutable delivery record (status pending/delivered/"
            "failed, channel, group, timestamps, error) and is read-only."
        ),
    },
    {
        "id": "mcp-sessions",
        "topic": "REFERENCE FACT — MCP sessions (binding, passthrough, re-auth)",
        "keywords": [
            "mcp session", "mcp sessions", "session", "sessions", "server session",
            "default session", "passthrough", "identity binding", "role binding",
            "credential requirement", "reauth", "re-auth", "requires_reauth",
            "session credential", "stored credential", "platform held",
        
            "session",
            "sessions",
            "passthrough",
            "reauth",
            "default",
            "binding",],
        "rule_text": (
            "MCP SESSIONS (reference fact): a session is a named connection "
            "configuration that belongs to exactly ONE MCP server — its name "
            "is unique per server, at most one session per server is the "
            "default, and the FIRST session of a server becomes the default "
            "automatically. A session declares an auth type and a credential "
            "requirement: 'passthrough' forwards the executing identity's own "
            "token and therefore declares per-identity credentials, while "
            "stored-credential sessions (API key, bearer token, basic auth, "
            "OAuth2) are platform-held and cannot declare per-identity "
            "credentials. Session credential material is entered and rotated "
            "ONLY in the MCP Hub UI — the assistant never accepts or echoes "
            "it, and omitting it on update preserves the stored value. A "
            "session may be bound to an agent identity or a role. Token state "
            "is reported as indicators: requires_reauth plus a stored reason "
            "means the provider rejected the refresh and the session must be "
            "re-authenticated in the UI (other sessions are unaffected). "
            "Creating/updating a session runs the existing connection test "
            "and reports its result informationally. Reading sessions "
            "requires integration::mcp_hub manage, mirroring REST."
        ),
    },
    {
        "id": "agent-clients-and-api-keys",
        "topic": "REFERENCE FACT — agent clients vs agent API keys",
        "keywords": [
            "agent client", "agent clients", "client", "clients", "publishable",
            "allowed origins", "origin allowlist", "rate limit", "rate_limit_window",
            "client credential", "client secret", "api key", "api keys",
            "agent api key", "key binding", "revoke key", "revoke client",
        
            "client",
            "clients",
            "publishable",
            "origin",
            "origins",
            "rate",
            "limit",
            "key",
            "keys",
            "revoke",],
        "rule_text": (
            "AGENT CLIENTS vs AGENT API KEYS (reference fact): they are "
            "different things. An AGENT CLIENT is an access grant bound to "
            "exactly ONE agent type for its input interface only (a "
            "conversation turn or a typed submit) — it is NOT an identity, "
            "cannot list or call tools, and never reaches the MCP hub. Its "
            "credential class is fixed at creation: the default class is "
            "server-side, while the 'publishable' class is browser-safe but "
            "REQUIRES at least one "
            "allowed origin (wildcards such as https://*.acme.com are "
            "supported) because requests from a non-allowlisted origin, or "
            "with no Origin header, are rejected at the gateway. Rate limits "
            "are enforced per client over a per-minute/per-hour/per-day "
            "window. Only allowed origins, rate limits and the active/"
            "inactive state are updatable after creation; revocation is a "
            "non-destructive state change (the row is kept for audit) and "
            "credential rotation is UI-only, with the minted value shown once "
            "there. An AGENT API KEY authenticates AS an agent identity plus "
            "an agent role (the identity must already be assigned to that "
            "role) and inherits the role's permissions; its value is shown "
            "once in the API Keys UI and is never returned by a tool. Keys "
            "may carry an expiry; revoking a key is idempotent and immediate. "
            "The API-key surface requires manage for EVERY operation, list "
            "and get included."
        ),
    },
    {
        "id": "user-roles-and-permission-policies",
        "topic": "REFERENCE FACT — user roles and permission policy authoring",
        "keywords": [
            "user role", "user roles", "role", "roles", "permission policy",
            "permission policies", "policy", "policy statement", "permission",
            "permissions", "resource type", "wildcard", "allow", "deny",
            "grant permission", "role permission",
        
            "role",
            "roles",
            "policy",
            "policies",
            "permission",
            "permissions",
            "statement",
            "wildcard",],
        "rule_text": (
            "USER ROLES AND PERMISSION POLICIES (reference fact): a USER ROLE "
            "is a named permission set for people (distinct from an AGENT "
            "role, which grants skills/SOPs to agents); its name is unique "
            "per tenant and system roles cannot be modified. Permissions are "
            "carried by POLICY STATEMENTS, which are CHILDREN of a role: each "
            "statement has an effect (allow or deny), a MODULE field that "
            "names a manifest RESOURCE TYPE — the 'module::submodule' form "
            "such as agent::skills, integration::mcp_hub, system::permissions "
            "or tenant::members, NOT a bare module name like 'agent' or "
            "'integration' — a list of ACTIONS that must be declared by the "
            "manifest (read, create, update, manage, view, ...), and a list "
            "of RESOURCES that may name a type, a type wildcard (agent::*) or "
            "the global wildcard (*::*) with an optional resource id. "
            "Statements are additive through the assistant — removal is "
            "delete-shaped and never exposed. Changing a role or a statement "
            "takes effect on the next authorization check (no restart). "
            "Authoring these requires system::permissions manage; reading "
            "requires read."
        ),
    },
    {
        "id": "system-configuration-children",
        "topic": "REFERENCE FACT — tenant-scoped system configuration children",
        "keywords": [
            "system configuration", "system config", "assistant model",
            "authoring model", "workflow generation model", "optimizer model",
            "workspace model", "conversation turn ttl", "resume ttl",
            "answerable window", "tenant setting", "tenant settings",
        
            "configuration",
            "config",
            "assistant",
            "authoring",
            "optimizer",
            "ttl",
            "window",
            "model",],
        "rule_text": (
            "TENANT-SCOPED SYSTEM CONFIGURATION (reference fact): one "
            "aggregate read exposes four children per tenant. Three are "
            "MODEL selections and are writable: the Control Center Assistant "
            "model, the workspace AUTHORING model (Skill/SOP generation and "
            "implementation/optimization plans) and the OPTIMIZER model "
            "(optional; inherits the authoring model when unset). Each "
            "selection must be an ENABLED model of one of the tenant's Model "
            "Configurations; a value that is not in the enabled catalogue is "
            "rejected. The fourth child is the conversation-turn answerable "
            "window (resume TTL) in seconds — it is READ-ONLY in this family "
            "and is written through the TENANT SETTING family under the key "
            "conversation_turn_resume_ttl_seconds (minimum 30 seconds, "
            "default 86400). Reading the configuration mirrors the REST "
            "model-config gates (bare agent read); writing requires the "
            "agent update action. There is no create: the three model "
            "children are updated in place."
        ),
    },
    {
        "id": "decision-availability-cascade",
        "topic": (
            "REFERENCE FACT — Decision Model availability (parent-scoped, "
            "manual vs vendor-cascaded)"
        ),
        "keywords": [
            "decision availability", "model availability", "availability",
            "vendor cascaded", "vendor_cascaded", "manual disable",
            "disabled reason", "enable model", "disable model", "model enabled",
            "cascade",
        
            "availability",
            "cascade",
            "cascaded",
            "vendor",
            "disable",
            "enable",
            "model",],
        "rule_text": (
            "DECISION MODEL AVAILABILITY (reference fact): availability rows "
            "are CHILDREN of a Decision Model Provider — one row per (parent "
            "provider, model name) pair, so there is no create; a row is "
            "addressed by its id or by the parent provider plus the model "
            "name, and every lookup resolves the parent inside the session "
            "tenant. Two disable sources exist: MANUAL (an operator disabled "
            "this single model) and VENDOR-CASCADED (the parent provider is "
            "disabled, so all its models are effectively disabled). Only "
            "'manual' can be set through the assistant: the cascaded reason "
            "is DERIVED, and is produced by toggling the parent provider's "
            "enabled flag, so a request to disable a whole vendor belongs on "
            "the provider, not on a model row. Manually disabled rows keep "
            "their state across a vendor re-enable. Selection for decision "
            "tools requires the model to be enabled effectively (provider "
            "enabled AND model enabled)."
        ),
    },
    {
        "id": "tenant-admin-surfaces",
        "topic": "REFERENCE FACT — tenant settings, members and invitations",
        "keywords": [
            "tenant setting", "tenant settings", "workspace settings",
            "tenant member", "tenant members", "member", "members", "membership",
            "invite", "invitation", "invitations", "tenant role", "suspend member",
            "root member", "owner membership", "user quota", "invite member",
        
            "member",
            "members",
            "membership",
            "invite",
            "invitation",
            "invitations",
            "settings",
            "owner",
            "quota",],
        "rule_text": (
            "TENANT ADMIN SURFACES (reference fact): tenant SETTINGS are a "
            "per-tenant key/value store addressed by key (single row per "
            "tenant + key, so an update upserts by key — there is no create). "
            "MEMBERS are the people in the workspace: only their tenant role "
            "and status (active or suspended) can be changed through the "
            "assistant — membership is created by an INVITATION, never "
            "directly, and membership removal is not exposed. The ROOT "
            "(owner) membership is immutable: it can never be demoted, "
            "suspended or removed, by anyone. INVITATIONS carry an invitee "
            "email, a tenant role (never platform-admin) and an expiry in "
            "days (1–30, default 7); the acceptance token is shown once in "
            "the Tenant Admin UI and never returned by a tool, invitation "
            "creation is users-quota-gated (an exhausted quota returns a "
            "structured tier/limit/usage refusal and writes nothing), and "
            "revoking a pending invitation is an idempotent non-destructive "
            "state change (a non-pending invitation is a no-op success). All "
            "three surfaces are self-addressed: the tenant always comes from "
            "the session and is never an argument. Reading requires "
            "tenant::settings / tenant::members read; writing requires "
            "manage (invitation creation maps to create)."
        ),
    },
    {
        "id": "tenant-identity-provider",
        "topic": "REFERENCE FACT — tenant identity-provider configuration",
        "keywords": [
            "identity provider", "identity providers", "idp", "oidc",
            "single sign-on", "sso", "issuer", "issuer url", "discovery",
            "client id", "public client", "scopes", "default tenant role",
            "jit role", "sign-in provider", "provider scope",
        
            "identity",
            "provider",
            "providers",
            "idp",
            "oidc",
            "issuer",
            "discovery",
            "sso",
            "sign-in",],
        "rule_text": (
            "TENANT IDENTITY PROVIDER (reference fact): each tenant uses ONLY "
            "its own identity provider — one configuration per (tenant, "
            "scope) slot, where scope is 'user' (the sign-in provider) or "
            "‘agent’ (the agent realm). A configuration carries the provider "
            "type (oidc_generic, keycloak, azure_entraid), a display name, "
            "the issuer URL, the confidential client id, an optional PUBLIC "
            "client id (required for the user scope — the browser performs "
            "authorize + PKCE and must never hold a credential), scopes "
            "(space-delimited), an enabled flag and an optional JIT default "
            "tenant role granted on a user's FIRST sign-in (one of the four "
            "seeded preset keys; unset means the tenant stays "
            "invitation-only). The issuer's discovery document is validated "
            "BEFORE anything is stored, so an invalid or unreachable issuer "
            "writes nothing; a successful write hot-reloads the provider "
            "registry for that slot, so sign-in is not broken by the change. "
            "The client credential is write-only: omitting it on update "
            "preserves the stored value and the result reports only a "
            "configured indicator. Only the session tenant's own slot is "
            "addressable — another tenant's provider behaves exactly like a "
            "missing one, and root/platform provider administration is out of "
            "reach."
        ),
    },
    {
        "id": "api-integrations",
        "topic": (
            "REFERENCE FACT — API integrations: OpenAPI operations exposed as "
            "shared tools"
        ),
        "keywords": [
            "api integration", "api integrations", "openapi", "rest api",
            "api tool", "api tools", "operation catalogue", "operation catalog",
            "expose operation", "curated description", "api session", "api key",
            "bearer token", "basic auth", "openapi 3", "swagger", "api slug",
            "api_integration", "api_session", "postman",
        ],
        "rule_text": (
            "API INTEGRATIONS (reference fact): an API integration turns an "
            "OpenAPI 3.x JSON/YAML specification into ordinary shared tools "
            "named `<slug>____<operation>` (same registry, permissions, skill "
            "bindings and lazy loading as MCP tools). Only OpenAPI 3.x is "
            "accepted (Swagger 2.0 and malformed specs are rejected with "
            "structured errors and create NO version). Slugs are unique per "
            "tenant across MCP servers AND API integrations and must not be "
            "system, decision, cc or start with system-, decision- or cc-. "
            "Creating the integration (`create_api_integration`) saves basic "
            "info; an initial `spec_content` or `spec_source_url` import "
            "creates draft VERSION 1 with the FULL operation catalogue "
            "persisted (exposed and unexposed; all unexposed by default); the "
            "resolved source URL is saved on the version and inherited on "
            "later upgrades. Relative OpenAPI server URLs (e.g. servers[0].url "
            "= '/api') are resolved against the source URL when imported from a "
            "URL, so hosted specs with relative servers import cleanly. Slug is "
            "editable only before any specification "
            "or projected tools exist. `get_api_integration` accepts "
            "`test_operation` to try an operation (draft/active/historical) "
            "against the configured session and returns result/error in "
            "`test_result`. Curation edits — "
            "`operation_curation` exposure toggles and curated descriptions — "
            "update the version IN PLACE and never create a version: on the "
            "active version the stable tool row appears/disappears "
            "immediately while grants and skill bindings are preserved; on a "
            "draft/inactive version the catalogue changes only. Effective "
            "description = curated_description when non-empty else the API "
            "description. A tool's stable identity derives from operationId "
            "else method + path, so renaming operationId or changing "
            "method/path without operationId creates a different tool row. "
            "API sessions are children of ONE integration and shared across "
            "all versions: allowed auth types are API key, bearer token, "
            "basic auth and none (oauth2 and passthrough are MCP-only and "
            "rejected); session names are unique per integration; a sole "
            "session is automatically the default; non-credential credential_config "
            "supports presets — Bearer ({in:'header', name:'Authorization', "
            "as_bearer:true}), X-API-Key ({in:'header', name:'X-API-Key'}), "
            "query ({in:'query', name:'key'}) or Advanced ({in:'header', "
            "name:'<header>', value_template:'Token <key-placeholder>'}; the "
            "value_template MUST interpolate the provider's key placeholder); "
            "credential values are "
            "UI-only and never accepted or echoed — results report a configured "
            "indicator only, and omitting a credential on update preserves the "
            "stored value. Activation requires at least one exposed operation "
            "with a non-empty effective description and at least one active "
            "usable session (credentials configured or auth_type none). "
            "Deletion is not exposed through the assistant."
        ),
    },
    {
        "id": "api-integration-versions",
        "topic": (
            "REFERENCE FACT — API integration versions, upgrade save, "
            "activation and rollback"
        ),
        "keywords": [
            "api version", "api integration version", "upgrade api",
            "upgrade specification", "candidate spec", "compare api",
            "changed operations", "no changes", "activate version",
            "rollback api", "rollback version", "discard version",
            "version activation", "api upgrade", "re-import", "openapi upgrade",
            "activate_api_version",
        ],
        "rule_text": (
            "API INTEGRATION VERSIONS (reference fact): an integration owns "
            "ordered version snapshots; initial import is version 1; at most "
            "one version is active (`active_version_id`). Saving an upgraded "
            "specification (`candidate_spec_content` or "
            "`candidate_spec_source_url`, update_api_integration; the URL is "
            "saved on the new version and inherited later) "
            "compares it with the active version by stable identity and "
            "returns only ADDED / REMOVED / MODIFIED operations with fact "
            "labels (path, method, parameters, request body, response schema, "
            "summary, API description) — unchanged operations are excluded; "
            "matching operations copy forward exposure and curated "
            "descriptions, added operations default unexposed. A new DRAFT, "
            "NON-ACTIVE version is created ONLY when something actually "
            "changed (spec facts or candidate curation such as exposure / "
            "description edits); with no changes the result says 'No changes' "
            "and creates nothing; invalid specs and tenant-wide tool-name "
            "collisions create nothing and leave the active version untouched. "
            "Activation (`activate_version` by version id or version_number) "
            "is the ONLY cutover: it validates prerequisites/collisions, "
            "demotes the previous active version to inactive, promotes the "
            "target with activator/timestamp traceability, projects its "
            "selected operations and hides absent/unselected ones while "
            "preserving tool rows, permission grants and skill bindings, and "
            "updates the integration's displayed base URL to the active "
            "version snapshot. Rollback is simply activating an older version. "
            "Integration-level lifecycle flags `activate_integration` / "
            "`deactivate_integration` mirror the UI buttons; `test_operation` "
            "on get_api_integration tests one operation against the configured "
            "session. Sessions and credentials are never versioned. Only the active "
            "version and the latest draft are editable; other inactive "
            "versions are view-only (edits return a conflict). `discard_version` "
            "removes an unactivated draft version only — the active version "
            "can never be discarded. No upgrade is applied automatically and "
            "no version is activated without explicit confirmation: every "
            "curation/save/activation write goes through the canonical "
            "preview table and approval, the preview must enumerate the "
            "operation changes, the new-version summary (or 'No changes') and "
            "for activation the version, exposed counts and the preserved "
            "bindings/sessions note; there is no accept-all or per-change "
            "approval workflow, and retried confirmed writes are idempotent."
        ),
    },
)

#: Lower-cased token → set of entry indexes (built once at import).
_INDEX: dict[str, set[int]] = {}
for _i, _entry in enumerate(_KNOWLEDGE_ENTRIES):
    for _kw in _entry["keywords"]:
        _INDEX.setdefault(_kw.lower(), set()).add(_i)


def search_knowledge(query: str, top_k: int = 3) -> list[dict[str, Any]]:
    """Keyword-scored search over the corpus (deterministic, no LLM).

    Scores = matched keyword count (weighted 3) + query-token overlap with
    topic/rule text (weighted 1). Returns the ``top_k`` best entries with
    score > 0, each as ``{id, topic, rule_text, score}``.
    """
    if not query or not query.strip():
        return []
    tokens = {
        t
        for t in query.lower().replace(",", " ").replace("?", " ").split()
        if len(t) > 1
    }
    if not tokens:
        return []

    scores: dict[int, float] = {}
    for token in tokens:
        for idx in _INDEX.get(token, ()):
            scores[idx] = scores.get(idx, 0.0) + 3.0
        # Substring fallback so "models" matches keyword "model" and rule text.
        for idx, entry in enumerate(_KNOWLEDGE_ENTRIES):
            hay = f"{entry['topic']} {entry['rule_text']}".lower()
            if token in hay:
                scores[idx] = scores.get(idx, 0.0) + 1.0

    ranked = sorted(
        ((idx, s) for idx, s in scores.items() if s > 0),
        key=lambda pair: (-pair[1], pair[0]),
    )[: max(1, min(top_k, 10))]

    return [
        {
            "id": _KNOWLEDGE_ENTRIES[idx]["id"],
            "topic": _KNOWLEDGE_ENTRIES[idx]["topic"],
            "rule_text": _KNOWLEDGE_ENTRIES[idx]["rule_text"],
            "score": round(score, 2),
        }
        for idx, score in ranked
    ]


def get_entry_count() -> int:
    """Return the number of corpus entries (used by tests/meta tools)."""
    return len(_KNOWLEDGE_ENTRIES)
