"""Tenant-adoption re-protection tests (Phase 4.7).

Adopted rows were sealed under the platform scope before adoption; once
re-homed to a tenant they must decrypt under the tenant scope and no longer
under the platform scope. The conversion is idempotent.
"""
from __future__ import annotations

import json
import uuid

import pytest

from app.core.credential_vault import get_vault
from app.core.secret_envelope import SecretBindingError
from app.core.secret_registry import build_secret_context
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.tenant import Tenant
from app.services.security.backfill_service import reprotect_tenant_secrets
from app.services.tenancy.tenant_adoption_service import TenantAdoptionService


def _tenant() -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    return Tenant(
        id=uuid.uuid4(), name=f"Adopt {suffix}", slug=f"adopt-{suffix}"
    )


async def _platform_envelope(db, record_id, plaintext: str) -> str:
    return await get_vault().encrypt_scoped(
        plaintext,
        build_secret_context(
            "model_configs", "encrypted_api_key", record_id, None
        ),
        db,
    )


class TestReprotectTenantSecrets:
    async def test_platform_scope_becomes_tenant_bound(self, db_session):
        tenant = _tenant()
        cfg = ModelConfig(
            id=uuid.uuid4(),
            tenant_id=None,
            display_name=f"reprotect-{uuid.uuid4().hex[:6]}",
            provider_type=ModelProvider.openai,
            api_base_url="https://api.openai.com/v1",
            encrypted_api_key=None,
            enabled_models=[],
        )
        db_session.add_all([tenant, cfg])
        await db_session.flush()
        cfg.encrypted_api_key = await _platform_envelope(
            db_session, cfg.id, json.dumps({"api_key": "adopted-key"})
        )
        # Adoption re-homes the row first; the value is still platform-bound.
        cfg.tenant_id = tenant.id
        await db_session.flush()

        summary = await reprotect_tenant_secrets(db_session, tenant.id)
        assert summary["converted"] >= 1

        await db_session.refresh(cfg)
        assert cfg.encrypted_api_key.startswith("phnv1$")
        assert cfg.encrypted_api_key.split("$")[1] == f"t:{tenant.id}"

        # Decrypts under the tenant scope...
        plaintext = await get_vault().decrypt_scoped(
            cfg.encrypted_api_key,
            build_secret_context(
                "model_configs", "encrypted_api_key", cfg.id, tenant.id
            ),
            db_session,
        )
        assert json.loads(plaintext)["api_key"] == "adopted-key"

        # ...and no longer under the platform scope.
        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                cfg.encrypted_api_key,
                build_secret_context(
                    "model_configs", "encrypted_api_key", cfg.id, None
                ),
                db_session,
            )

    async def test_already_tenant_bound_is_skipped(self, db_session):
        tenant = _tenant()
        cfg = ModelConfig(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            display_name=f"idem-{uuid.uuid4().hex[:6]}",
            provider_type=ModelProvider.openai,
            api_base_url="https://api.openai.com/v1",
            encrypted_api_key=None,
            enabled_models=[],
        )
        db_session.add_all([tenant, cfg])
        await db_session.flush()
        cfg.encrypted_api_key = await get_vault().encrypt_scoped(
            "tenant-key",
            build_secret_context(
                "model_configs", "encrypted_api_key", cfg.id, tenant.id
            ),
            db_session,
        )
        await db_session.flush()
        before = cfg.encrypted_api_key

        summary = await reprotect_tenant_secrets(db_session, tenant.id)
        await db_session.refresh(cfg)
        assert cfg.encrypted_api_key == before
        assert summary["locations"]["model_configs.encrypted_api_key"]["converted"] == 0


class TestAdoptionIntegration:
    async def test_adopt_system_tenant_reprotects_secrets(self, db_session):
        cfg = ModelConfig(
            id=uuid.uuid4(),
            tenant_id=None,
            display_name=f"adopt-svc-{uuid.uuid4().hex[:6]}",
            provider_type=ModelProvider.openai,
            api_base_url="https://api.openai.com/v1",
            encrypted_api_key=None,
            enabled_models=[],
        )
        db_session.add(cfg)
        await db_session.flush()
        cfg.encrypted_api_key = await _platform_envelope(
            db_session, cfg.id, json.dumps({"api_key": "adopt-me"})
        )
        await db_session.flush()

        summary = await TenantAdoptionService().adopt_system_tenant(db_session)
        root_id = uuid.UUID(summary["tenant_id"])
        assert summary["secrets_reprotected"]["converted"] >= 1

        await db_session.refresh(cfg)
        assert cfg.tenant_id == root_id
        assert cfg.encrypted_api_key.split("$")[1] == f"t:{root_id}"

        plaintext = await get_vault().decrypt_scoped(
            cfg.encrypted_api_key,
            build_secret_context(
                "model_configs", "encrypted_api_key", cfg.id, root_id
            ),
            db_session,
        )
        assert json.loads(plaintext)["api_key"] == "adopt-me"
