"""Tests for the read-only protection audit (Phase 4.2 / 4.6).

The audit is value-free: it classifies every registered location and reports
counts + location names only.
"""
from __future__ import annotations

import base64
import json
import uuid

from app.core.credential_vault import get_vault
from app.core.secret_registry import build_secret_context
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.mcp_hub import McpServer
from app.services.security.protection_audit import (
    ENVELOPE,
    LEGACY,
    PLAINTEXT_SUSPECT,
    UNREADABLE,
    ProtectionAudit,
    run_protection_audit,
)


def _model_config(**overrides) -> ModelConfig:
    values = {
        "id": uuid.uuid4(),
        "tenant_id": None,
        "display_name": f"audit-{uuid.uuid4().hex[:8]}",
        "provider_type": ModelProvider.openai,
        "api_base_url": "https://api.openai.com/v1",
        "encrypted_api_key": None,
        "enabled_models": [],
    }
    values.update(overrides)
    return ModelConfig(**values)


async def _envelope(db, record_id, tenant_id, plaintext: str) -> str:
    return await get_vault().encrypt_scoped(
        plaintext,
        build_secret_context(
            "model_configs", "encrypted_api_key", record_id, tenant_id
        ),
        db,
    )


def _model_report(report):
    return next(
        item
        for item in report.locations
        if item.location == "model_configs.encrypted_api_key"
    )


class TestAuditClassification:
    async def test_classifies_envelope_legacy_plaintext_unreadable(
        self, db_session
    ):
        envelope_cfg = _model_config()
        legacy_cfg = _model_config(
            encrypted_api_key=get_vault().encrypt('{"api_key": "legacy"}')
        )
        plaintext_cfg = _model_config(
            encrypted_api_key="plaintext-not-a-ciphertext"
        )
        unreadable_cfg = _model_config(
            encrypted_api_key=base64.b64encode(b"\x00" * 40).decode("ascii")
        )
        db_session.add_all(
            [envelope_cfg, legacy_cfg, plaintext_cfg, unreadable_cfg]
        )
        await db_session.flush()
        envelope_cfg.encrypted_api_key = await _envelope(
            db_session, envelope_cfg.id, None, '{"api_key": "new"}'
        )
        await db_session.flush()

        report = await ProtectionAudit().run(db_session)
        item = _model_report(report)
        assert item.counts[ENVELOPE] == 1
        assert item.counts[LEGACY] == 1
        assert item.counts[PLAINTEXT_SUSPECT] == 1
        assert item.counts[UNREADABLE] == 1
        assert item.has_problems is True
        assert report.ok is False

    async def test_hashed_locations_are_asserted(self, db_session):
        report = await run_protection_audit(db_session)
        hashed = [
            item
            for item in report.locations
            if item.protection == "hashed"
        ]
        assert {item.location for item in hashed} == {
            "platform_users.password_credential",
            "agent_api_keys.key_hash",
            "agent_clients.key_hash",
            "tenant_invitations.token_hash",
        }
        # No hashed location is ever counted as an envelope.
        for item in hashed:
            assert item.counts[ENVELOPE] == 0

    async def test_oauth_blob_plaintext_is_flagged(self, db_session):
        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=None,
            name="blob-server",
            slug=f"blob-{uuid.uuid4().hex[:8]}",
            base_url="https://mcp.example.test",
            oauth_config={"client_id": "c", "client_secret": "leaked"},
        )
        db_session.add(server)
        await db_session.flush()

        report = await ProtectionAudit().run(db_session)
        item = next(
            entry
            for entry in report.locations
            if entry.location == "mcp_servers.encrypted_oauth_client_secret"
        )
        assert item.counts[PLAINTEXT_SUSPECT] >= 1
        assert item.plaintext_blob_rows >= 1

    async def test_credential_bearing_base_url_is_flagged(self, db_session):
        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=None,
            name="bad-url",
            slug=f"bad-{uuid.uuid4().hex[:8]}",
            base_url="https://user:pass@mcp.example.test/sse",
        )
        db_session.add(server)
        await db_session.flush()

        report = await ProtectionAudit().run(db_session)
        finding = next(
            item
            for item in report.address_findings
            if item.location == "mcp_servers.base_url"
        )
        assert finding.credential_bearing == 1
        assert report.ok is False

    async def test_report_is_value_free(self, db_session):
        sentinel = "sk-audit-sentinel-9911"
        db_session.add(
            _model_config(encrypted_api_key=get_vault().encrypt(
                json.dumps({"api_key": sentinel})
            ))
        )
        await db_session.flush()

        report = await ProtectionAudit().run(db_session)
        payload = report.to_dict()
        assert sentinel not in json.dumps(payload)
        assert payload["ok"] is False
        assert payload["verdict"] == "fail"


class TestVerdictOnProtectedEstate:
    """S28 — the verification verdict is a pass when nothing is unprotected."""

    async def test_empty_estate_passes(self, db_session):
        """A migrated estate with no secret rows has nothing to flag."""
        report = await run_protection_audit(db_session)
        assert report.ok is True
        assert report.to_dict()["verdict"] == "pass"
        # Every registered location is still named, so the report is evidence
        # the audit actually ran rather than silently skipping.
        assert report.locations
        for item in report.locations:
            assert item.counts[LEGACY] == 0
            assert item.counts[PLAINTEXT_SUSPECT] == 0
            assert item.counts[UNREADABLE] == 0

    async def test_envelope_only_estate_passes(self, db_session):
        """Envelope-protected rows (incl. the OAuth server column) pass."""
        cfg = _model_config()
        db_session.add(cfg)
        await db_session.flush()
        cfg.encrypted_api_key = await _envelope(
            db_session, cfg.id, None, json.dumps({"api_key": "sk-protected"})
        )

        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=None,
            name="protected-server",
            slug=f"protected-{uuid.uuid4().hex[:8]}",
            base_url="https://mcp.example.test",
            oauth_config={"client_id": "c"},
        )
        db_session.add(server)
        await db_session.flush()
        server.encrypted_oauth_client_secret = await get_vault().encrypt_scoped(
            "oauth-release-secret",
            build_secret_context(
                "mcp_servers",
                "encrypted_oauth_client_secret",
                server.id,
                None,
            ),
            db_session,
        )
        await db_session.flush()

        report = await run_protection_audit(db_session)
        payload = report.to_dict()
        assert report.ok is True
        assert payload["verdict"] == "pass"
        assert _model_report(report).counts[ENVELOPE] == 1
        assert "oauth-release-secret" not in json.dumps(payload)
