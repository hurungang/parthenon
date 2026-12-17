"""Assistant knowledge corpus coverage for API integrations (Task 5.8 / S63)."""
from __future__ import annotations

from app.services.agents.assistant_knowledge import (
    _KNOWLEDGE_ENTRIES,
    search_knowledge,
)


def _by_id():
    return {e["id"]: e for e in _KNOWLEDGE_ENTRIES}


def test_api_integration_entries_exist():
    entries = _by_id()
    assert "api-integrations" in entries
    assert "api-integration-versions" in entries


def test_api_integration_facts_are_retrievable():
    for query in (
        "create api integration openapi",
        "expose operation curated description",
        "api session bearer token",
    ):
        results = search_knowledge(query, top_k=5)
        assert any(r["id"] == "api-integrations" for r in results), query


def test_versioning_activation_rollback_facts_are_retrievable():
    for query in (
        "upgrade api specification version",
        "activate version rollback",
        "changed operations no changes",
    ):
        results = search_knowledge(query, top_k=5)
        assert any(
            r["id"] == "api-integration-versions" for r in results
        ), query


def test_api_integration_knowledge_covers_required_rules():
    entries = _by_id()
    base = entries["api-integrations"]["rule_text"].lower()
    # OpenAPI 3.x only; swagger 2.0 rejected, no version created.
    assert "openapi 3.x" in base
    assert "swagger 2.0" in base
    # Full catalogue persisted per version; unexposed operations included.
    assert "full operation catalogue" in base
    assert "unexposed" in base
    # In-place curation never creates a version; effective description rule.
    assert "in place" in base and "never create a version" in base
    assert "curated_description" in base
    # Shared registry / naming / grants/bindings.
    assert "<slug>____<operation>" in base
    assert "grants" in base and "skill bindings" in base
    # Credentials never echoed; indicators only; omission preserves.
    assert "never accepted or echoed" in base
    assert "configured indicator" in base
    # Auth subset; oauth2/passthrough rejected.
    assert "oauth2" in base and "passthrough" in base
    # No deletion via assistant.
    assert "deletion is not exposed" in base

    versions = entries["api-integration-versions"]["rule_text"].lower()
    assert "version 1" in versions
    assert "at most one version is active" in versions
    assert "added" in versions and "removed" in versions and "modified" in versions
    assert "unchanged operations are excluded" in versions
    assert "no changes" in versions
    assert "draft, non-active" in versions or "draft, non-active version" in versions
    assert "only cutover" in versions
    assert "rollback" in versions
    assert "preview" in versions and "approval" in versions
    assert "no upgrade is applied automatically" in versions
    assert "sessions and credentials are never versioned" in versions
