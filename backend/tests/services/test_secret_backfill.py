"""Tests for the resumable secret backfill engine (Phase 4.2 – 4.5).

Covers dry-run, idempotent rerun, cursor resume, tenant derivation for both
direct and parent-scoped locations, and the plaintext OAuth secret
move-and-clear. Uses the real SQLite test schema and the real vault façade.
"""
from __future__ import annotations

import json
import uuid

from sqlalchemy import select

from app.core.credential_vault import get_vault
from app.core.secret_envelope import EnvelopeCipher
from app.core.secret_registry import build_secret_context
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.mcp_hub import McpServer, McpSession, McpSessionAuthType
from app.db.models.notifications import (
    ChannelProperty,
    ChannelType,
    NotificationChannel,
)
from app.db.models.platform_setting import PlatformSetting
from app.db.models.tenant import Tenant
from app.services.mcp.oauth_secret import resolve_server_oauth_client_secret
from app.services.security.backfill_service import (
    PROGRESS_SETTING_KEY,
    run_backfill,
)

SENTINEL = "sk-backfill-sentinel-7781"


def _tenant() -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    return Tenant(
        id=uuid.uuid4(), name=f"Backfill {suffix}", slug=f"backfill-{suffix}"
    )


def _model_config(tenant_id, value) -> ModelConfig:
    return ModelConfig(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        display_name=f"backfill-{uuid.uuid4().hex[:8]}",
        provider_type=ModelProvider.openai,
        api_base_url="https://api.openai.com/v1",
        encrypted_api_key=value,
        enabled_models=[],
    )


def _legacy(plaintext: str) -> str:
    return get_vault().encrypt(plaintext)


async def _decrypt(value: str, table: str, column: str, record_id, tenant_id, db):
    return await get_vault().decrypt_scoped(
        value, build_secret_context(table, column, record_id, tenant_id), db
    )


class TestDryRun:
    async def test_dry_run_classifies_without_writing(self, db_session):
        cfg = _model_config(None, _legacy(json.dumps({"api_key": SENTINEL})))
        db_session.add(cfg)
        await db_session.flush()
        original = cfg.encrypted_api_key

        result = await run_backfill(
            db_session,
            dry_run=True,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )

        assert result.dry_run is True
        assert result.locations[0].converted == 1
        await db_session.refresh(cfg)
        assert cfg.encrypted_api_key == original
        assert not EnvelopeCipher.is_envelope(cfg.encrypted_api_key)
        # No progress row was created by a dry run.
        row = (
            await db_session.execute(
                select(PlatformSetting).where(
                    PlatformSetting.key == PROGRESS_SETTING_KEY
                )
            )
        ).scalar_one_or_none()
        assert row is None


class TestIdempotentRerun:
    async def test_second_run_is_a_no_op(self, db_session):
        cfg = _model_config(None, _legacy(json.dumps({"api_key": SENTINEL})))
        db_session.add(cfg)
        await db_session.flush()

        first = await run_backfill(
            db_session,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )
        assert first.converted == 1
        await db_session.refresh(cfg)
        assert cfg.encrypted_api_key.startswith("phnv1$")
        after_first = cfg.encrypted_api_key
        assert await _decrypt(
            after_first, "model_configs", "encrypted_api_key", cfg.id, None, db_session
        ) == json.dumps({"api_key": SENTINEL})

        second = await run_backfill(
            db_session,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )
        assert second.converted == 0
        # The persisted cursor already sits at the last processed row, so a
        # completed batch is not reprocessed.
        assert second.processed == 0
        await db_session.refresh(cfg)
        assert cfg.encrypted_api_key == after_first


class TestCursorResume:
    async def test_resumes_after_persisted_cursor(self, db_session):
        first_cfg = _model_config(None, _legacy("first"))
        second_cfg = _model_config(None, _legacy("second"))
        db_session.add_all([first_cfg, second_cfg])
        await db_session.flush()

        ordered = (
            await db_session.execute(
                select(ModelConfig.id)
                .where(
                    ModelConfig.id.in_([first_cfg.id, second_cfg.id])
                )
                .order_by(ModelConfig.id)
            )
        ).scalars().all()
        cursor_id = ordered[0]
        # Pretend a previous run completed the first row.
        db_session.add(
            PlatformSetting(
                id=uuid.uuid4(),
                key=PROGRESS_SETTING_KEY,
                value={
                    "model_configs.encrypted_api_key": {
                        "last_processed_id": str(cursor_id),
                        "processed": 1,
                    }
                },
            )
        )
        await db_session.flush()

        result = await run_backfill(
            db_session,
            batch_size=1,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )
        assert result.processed == 1
        assert result.converted == 1

        await db_session.refresh(first_cfg)
        await db_session.refresh(second_cfg)
        values = {first_cfg.id: first_cfg.encrypted_api_key,
                  second_cfg.id: second_cfg.encrypted_api_key}
        assert not EnvelopeCipher.is_envelope(values[cursor_id])
        other_id = ordered[1]
        assert EnvelopeCipher.is_envelope(values[other_id])


class TestTenantDerivation:
    async def test_direct_tenant_location_uses_row_tenant(self, db_session):
        tenant = _tenant()
        cfg = _model_config(tenant.id, _legacy("provider-key"))
        db_session.add_all([tenant, cfg])
        await db_session.flush()

        await run_backfill(
            db_session,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )
        await db_session.refresh(cfg)
        assert cfg.encrypted_api_key.startswith("phnv1$")
        # Envelope scope token is the owning tenant.
        assert cfg.encrypted_api_key.split("$")[1] == f"t:{tenant.id}"
        assert await _decrypt(
            cfg.encrypted_api_key,
            "model_configs",
            "encrypted_api_key",
            cfg.id,
            tenant.id,
            db_session,
        ) == "provider-key"

    async def test_mcp_session_uses_server_tenant(self, db_session):
        tenant = _tenant()
        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name="srv",
            slug=f"srv-{uuid.uuid4().hex[:8]}",
            base_url="https://mcp.example.test",
        )
        session = McpSession(
            id=uuid.uuid4(),
            server_id=server.id,
            name="sess",
            auth_type=McpSessionAuthType.api_key,
            encrypted_credentials=_legacy('{"api_key": "session-key"}'),
        )
        db_session.add_all([tenant, server, session])
        await db_session.flush()

        await run_backfill(
            db_session,
            locations=["mcp_sessions.encrypted_credentials"],
            commit=False,
        )
        await db_session.refresh(session)
        assert session.encrypted_credentials.startswith("phnv1$")
        assert session.encrypted_credentials.split("$")[1] == f"t:{tenant.id}"
        assert await _decrypt(
            session.encrypted_credentials,
            "mcp_sessions",
            "encrypted_credentials",
            session.id,
            tenant.id,
            db_session,
        ) == '{"api_key": "session-key"}'

    async def test_channel_property_uses_channel_tenant(self, db_session):
        tenant = _tenant()
        channel = NotificationChannel(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name=f"chan-{uuid.uuid4().hex[:8]}",
            channel_type=ChannelType.SMTP,
            is_active=True,
        )
        prop = ChannelProperty(
            id=uuid.uuid4(),
            channel_id=channel.id,
            key="smtp_password",
            encrypted_value=_legacy("channel-secret"),
            is_secret=True,
        )
        db_session.add_all([tenant, channel, prop])
        await db_session.flush()

        await run_backfill(
            db_session,
            locations=["channel_properties.encrypted_value"],
            commit=False,
        )
        await db_session.refresh(prop)
        assert prop.encrypted_value.startswith("phnv1$")
        assert prop.encrypted_value.split("$")[1] == f"t:{tenant.id}"
        assert await _decrypt(
            prop.encrypted_value,
            "channel_properties",
            "encrypted_value",
            prop.id,
            tenant.id,
            db_session,
        ) == "channel-secret"


class TestPlaintextOAuthMoveAndClear:
    async def test_server_blob_secret_moves_and_clears(self, db_session):
        tenant = _tenant()
        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name="oauth-srv",
            slug=f"oauth-{uuid.uuid4().hex[:8]}",
            base_url="https://mcp.example.test",
            oauth_config={"client_id": "c", "client_secret": SENTINEL},
        )
        db_session.add_all([tenant, server])
        await db_session.flush()

        result = await run_backfill(
            db_session,
            locations=["mcp_servers.encrypted_oauth_client_secret"],
            commit=False,
        )
        assert result.locations[0].converted == 1
        assert result.locations[0].plaintext_blobs_cleared == 1

        await db_session.refresh(server)
        assert server.encrypted_oauth_client_secret.startswith("phnv1$")
        assert SENTINEL not in server.encrypted_oauth_client_secret
        assert server.oauth_config == {"client_id": "c"}
        assert await resolve_server_oauth_client_secret(server, db_session) == SENTINEL

        # Re-run is a no-op.
        second = await run_backfill(
            db_session,
            locations=["mcp_servers.encrypted_oauth_client_secret"],
            commit=False,
        )
        assert second.locations[0].converted == 0
        await db_session.refresh(server)
        assert server.oauth_config == {"client_id": "c"}

    async def test_session_blob_secret_moves_and_clears(self, db_session):
        tenant = _tenant()
        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name="oauth-sess-srv",
            slug=f"oauths-{uuid.uuid4().hex[:8]}",
            base_url="https://mcp.example.test",
        )
        session = McpSession(
            id=uuid.uuid4(),
            server_id=server.id,
            name="sess",
            auth_type=McpSessionAuthType.oauth2,
            oauth_metadata={
                "token_url": "https://auth.example.test/token",
                "client_id": "c",
                "client_secret": SENTINEL,
            },
        )
        db_session.add_all([tenant, server, session])
        await db_session.flush()

        result = await run_backfill(
            db_session,
            locations=["mcp_sessions.encrypted_oauth_client_secret"],
            commit=False,
        )
        assert result.locations[0].converted == 1

        await db_session.refresh(session)
        assert session.encrypted_oauth_client_secret.startswith("phnv1$")
        assert "client_secret" not in session.oauth_metadata
        assert session.oauth_metadata["client_id"] == "c"
        assert await _decrypt(
            session.encrypted_oauth_client_secret,
            "mcp_sessions",
            "encrypted_oauth_client_secret",
            session.id,
            tenant.id,
            db_session,
        ) == SENTINEL


class TestDryRunMatchesAudit:
    """S25 — a dry run classifies exactly what the audit reports."""

    async def test_dry_run_counts_match_audit(self, db_session):
        from app.services.security.protection_audit import LEGACY, ProtectionAudit

        db_session.add(_model_config(None, _legacy("legacy-a")))
        db_session.add(_model_config(None, _legacy("legacy-b")))
        await db_session.flush()

        report = await ProtectionAudit().run(db_session)
        audit_item = next(
            item
            for item in report.locations
            if item.location == "model_configs.encrypted_api_key"
        )

        result = await run_backfill(
            db_session,
            dry_run=True,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )
        location = result.locations[0]

        assert location.converted == audit_item.counts[LEGACY]
        assert location.converted == 2
        assert result.failed == 0


class TestPerRowFailureIsolation:
    """S26 — one failing row is recorded and does not abort the run."""

    async def test_failing_row_does_not_abort_the_batch(self, db_session, monkeypatch):
        bad = _model_config(None, _legacy("bad-row"))
        good = _model_config(None, _legacy("good-row"))
        db_session.add_all([bad, good])
        await db_session.flush()

        vault = get_vault()
        real_encrypt = vault.encrypt_scoped

        async def _flaky(value, context, db):
            if context.record_id == str(bad.id):
                raise RuntimeError("simulated per-row failure")
            return await real_encrypt(value, context, db)

        monkeypatch.setattr(vault, "encrypt_scoped", _flaky)

        result = await run_backfill(
            db_session,
            locations=["model_configs.encrypted_api_key"],
            commit=False,
        )

        assert result.failed == 1
        assert result.converted == 1
        assert result.processed == 2
        # The run continued past the failure: the good row is an envelope and
        # the failing row is left exactly as it was (never blanked).
        await db_session.refresh(bad)
        await db_session.refresh(good)
        assert not EnvelopeCipher.is_envelope(bad.encrypted_api_key)
        assert bad.encrypted_api_key
        assert good.encrypted_api_key.startswith("phnv1$")
