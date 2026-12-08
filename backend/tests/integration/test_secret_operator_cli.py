"""Operator CLI coverage for the secret-protection commands (Phase 4/6).

Exercises the real ``python -m app.cli`` entry points in-process:

* ``secrets-audit`` — exit code is the machine-checkable verdict and the
  output is value-free (counts + location names only);
* ``secrets-backfill --dry-run`` — classifies without writing;
* ``secrets-rotate-kek --dry-run`` — reports pending re-wraps without
  touching any data key;
* ``secrets-rotation-status`` — read-only.

The CLI commands are wired to the process-wide ``AsyncSessionLocal``. The
tests swap that factory for the isolated in-memory test schema so the
commands run end-to-end (argument parsing → service → summary → exit code)
without depending on the shared PostgreSQL scratch database that other
suites tear down. The backfill/rotation engines themselves are covered
against real rows by ``tests/services/test_secret_backfill.py`` /
``tests/services/test_secret_rotation.py``.

No real (non-dry-run) backfill or rotation is performed here; the conductor
runs the final acceptance audit.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.db.session as db_session_module
from app.cli import (
    _run_secrets_audit,
    _run_secrets_backfill,
    _run_secrets_rotate_kek,
    _run_secrets_rotation_status,
)
from app.core.credential_vault import get_vault
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.platform_setting import PlatformSetting
from app.db.models.tenant_data_key import TenantDataKey
from app.services.security.backfill_service import PROGRESS_SETTING_KEY

SENTINEL = "sk-cli-sentinel-please-redact-7788"


@pytest.fixture
def cli_session_local(monkeypatch, test_engine):
    """Point the CLI at the isolated in-memory test schema."""
    maker = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", maker)
    return maker


async def _add_model_config(cli_session_local, encrypted_api_key):
    config = ModelConfig(
        id=uuid.uuid4(),
        tenant_id=None,
        display_name=f"cli-{uuid.uuid4().hex[:8]}",
        provider_type=ModelProvider.openai,
        api_base_url="https://api.openai.com/v1",
        encrypted_api_key=encrypted_api_key,
        enabled_models=[],
    )
    async with cli_session_local() as session:
        session.add(config)
        await session.commit()
    return config


async def _delete_model_config(cli_session_local, config_id):
    async with cli_session_local() as session:
        row = await session.get(ModelConfig, config_id)
        if row is not None:
            await session.delete(row)
            await session.commit()


class TestAuditCli:
    async def test_clean_estate_exits_zero_with_pass_verdict(
        self, cli_session_local, capsys
    ):
        code = await _run_secrets_audit(SimpleNamespace(json=True))
        output = capsys.readouterr().out

        assert code == 0
        payload = json.loads(output)
        assert payload["ok"] is True
        assert payload["verdict"] == "pass"
        assert payload["locations"]
        assert "phnv1$" not in output

    async def test_plaintext_row_exits_non_zero_and_stays_value_free(
        self, cli_session_local, capsys
    ):
        config = await _add_model_config(cli_session_local, SENTINEL)
        try:
            code = await _run_secrets_audit(SimpleNamespace(json=True))
            output = capsys.readouterr().out
        finally:
            await _delete_model_config(cli_session_local, config.id)

        assert code == 1
        payload = json.loads(output)
        assert payload["ok"] is False
        assert payload["verdict"] == "fail"
        assert SENTINEL not in output

    async def test_human_report_names_locations_and_verdict(
        self, cli_session_local, capsys
    ):
        code = await _run_secrets_audit(SimpleNamespace(json=False))
        output = capsys.readouterr().out

        assert code == 0
        assert "Secret protection audit" in output
        assert "model_configs.encrypted_api_key" in output
        assert "verdict:" in output
        assert "phnv1$" not in output


class TestBackfillCli:
    async def test_dry_run_exits_zero_and_writes_nothing(
        self, cli_session_local, capsys
    ):
        legacy = get_vault().encrypt(json.dumps({"api_key": "sk-legacy-cli"}))
        config = await _add_model_config(cli_session_local, legacy)
        try:
            args = SimpleNamespace(
                dry_run=True,
                batch_size=50,
                location=None,
                after=None,
                json=True,
            )
            code = await _run_secrets_backfill(args)
            output = capsys.readouterr().out
        finally:
            async with cli_session_local() as session:
                refreshed = await session.get(ModelConfig, config.id)
                stored = refreshed.encrypted_api_key
                progress = (
                    await session.execute(
                        select(PlatformSetting).where(
                            PlatformSetting.key == PROGRESS_SETTING_KEY
                        )
                    )
                ).scalar_one_or_none()
                await session.rollback()
            await _delete_model_config(cli_session_local, config.id)

        assert code == 0
        payload = json.loads(output)
        assert payload["dry_run"] is True
        # The dry run classified the row but left the stored value untouched
        # and persisted no resume cursor.
        assert stored == legacy
        assert progress is None
        assert "sk-legacy-cli" not in output


class TestRotationCli:
    async def test_kek_dry_run_writes_nothing(self, cli_session_local, capsys):
        async with cli_session_local() as session:
            before = (
                await session.execute(
                    select(
                        TenantDataKey.id,
                        TenantDataKey.key_version,
                        TenantDataKey.external_key_generation,
                    ).order_by(TenantDataKey.id)
                )
            ).all()
            await session.rollback()

        args = SimpleNamespace(dry_run=True, resume=False, batch_size=50, json=True)
        code = await _run_secrets_rotate_kek(args)
        output = capsys.readouterr().out

        assert code == 0
        payload = json.loads(output)
        assert payload["operation"] == "kek_rotation"
        assert payload["dry_run"] is True

        async with cli_session_local() as session:
            after = (
                await session.execute(
                    select(
                        TenantDataKey.id,
                        TenantDataKey.key_version,
                        TenantDataKey.external_key_generation,
                    ).order_by(TenantDataKey.id)
                )
            ).all()
            await session.rollback()

        assert before == after, "dry-run mutated data keys"

    async def test_status_is_read_only(self, cli_session_local, capsys):
        code = await _run_secrets_rotation_status(SimpleNamespace(json=True))
        output = capsys.readouterr().out

        assert code == 0
        payload = json.loads(output)
        assert "active_generation" in payload
        assert "runs" in payload
        assert "keys" in payload
