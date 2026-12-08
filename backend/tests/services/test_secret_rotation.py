"""Tests for secret-key rotation (Phase 6.5).

Covers:

* zero-downtime reads while a tenant's previous data-key generation is still
  ``rotating`` (old envelopes keep decrypting because they carry their version);
* resume after a simulated interruption (persisted cursor, no double work);
* idempotent master-key re-wrap (rows already on the active generation skipped);
* the one-running-run-per-scope rule;
* master-key re-wrap correctness (the previous key can no longer unwrap a
  re-wrapped data key, the active key can);
* rotation never changes plaintext values;
* tenant-scoped failure attribution (the run names the tenant and scope).
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.core.key_management import (
    ProtectionKeyManager,
    SecretEnvelopeService,
    TenantKeyStore,
)
from app.core.secret_envelope import (
    EnvelopeCipher,
    SecretContext,
    SecretProtectionError,
    scope_token_for_tenant,
)
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.key_rotation_run import (
    KeyRotationRun,
    KeyRotationScope,
    KeyRotationStatus,
)
from app.db.models.tenant import Tenant
from app.db.models.tenant_audit_event import (
    TenantAuditEvent,
    TenantAuditEventType,
)
from app.db.models.tenant_data_key import (
    TenantDataKey,
    TenantDataKeyScope,
    TenantDataKeyStatus,
)
from app.db.tenant_scoping import execute_unscoped
from app.services.security.rotation_service import (
    OPERATION_KEK,
    RotationInProgressError,
    RotationPreconditionError,
    RotationService,
)

#: Distinct, non-placeholder master keys (>= 32 bytes, high character variety).
OLD_KEY = "old-master-key-8f3k2m9q7x1z5v4n6b0c2d8e"
NEW_KEY = "new-master-key-4t7y1u9i3o5p2a8s6d0f4g7h"
OLD_KEY_ID = "old"
NEW_KEY_ID = "new"

SENTINELS = [f"sk-rotation-sentinel-{i}-9921" for i in range(4)]


def _raw_old_manager() -> ProtectionKeyManager:
    return ProtectionKeyManager(primary_key=OLD_KEY, key_id=OLD_KEY_ID)


def _rotating_manager() -> ProtectionKeyManager:
    return ProtectionKeyManager(
        primary_key=NEW_KEY,
        key_id=NEW_KEY_ID,
        previous_key=OLD_KEY,
        previous_key_id=OLD_KEY_ID,
    )


def _tenant() -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    return Tenant(id=uuid.uuid4(), name=f"Rotate {suffix}", slug=f"rotate-{suffix}")


async def _seed_key_row(
    db_session,
    tenant_id: uuid.UUID | None,
    *,
    key_version: int = 1,
    manager: ProtectionKeyManager | None = None,
    status: TenantDataKeyStatus = TenantDataKeyStatus.active,
) -> tuple[TenantDataKey, bytes]:
    """Insert a wrapped data-key row (old generation) and return its raw key."""
    manager = manager or _raw_old_manager()
    scope_token = scope_token_for_tenant(tenant_id)
    data_key = os.urandom(32)
    row = TenantDataKey(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        scope=(
            TenantDataKeyScope.platform
            if tenant_id is None
            else TenantDataKeyScope.tenant
        ),
        key_version=key_version,
        external_key_generation=manager.active_key_id,
        wrapped_key_material=manager.wrap_data_key(
            data_key, scope=scope_token, key_version=key_version
        ),
        status=status,
    )
    db_session.add(row)
    await db_session.flush()
    return row, data_key


def _context(tenant_id, record_id, column="encrypted_api_key") -> SecretContext:
    return SecretContext(
        tenant_id=tenant_id,
        table="model_configs",
        column=column,
        record_id=str(record_id),
    )


def _seal(
    plaintext: str,
    context: SecretContext,
    data_key: bytes,
    *,
    version: int = 1,
    generation: str = OLD_KEY_ID,
) -> str:
    return EnvelopeCipher.from_settings().seal(
        plaintext,
        context,
        data_key=data_key,
        data_key_version=version,
        key_generation=generation,
    )


def _model_config(tenant_id, value: str) -> ModelConfig:
    return ModelConfig(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        display_name=f"rotation-{uuid.uuid4().hex[:8]}",
        provider_type=ModelProvider.openai,
        api_base_url="https://api.openai.com/v1",
        encrypted_api_key=value,
        enabled_models=[],
    )


def _cipher_service(store: TenantKeyStore, manager: ProtectionKeyManager):
    return SecretEnvelopeService(EnvelopeCipher.from_settings(), store, manager)


class TestKekRotation:
    async def test_rewrap_makes_previous_key_unusable_and_active_key_work(
        self, db_session
    ):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        service = _cipher_service(store, manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        key_row, _ = await _seed_key_row(db_session, tenant.id)

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_master_key(db_session)

        assert result.operation == OPERATION_KEK
        assert result.status == KeyRotationStatus.completed.value
        assert result.reencrypted_records == 1
        await db_session.refresh(key_row)
        assert key_row.external_key_generation == NEW_KEY_ID

        # The active key unwraps the re-wrapped material.
        assert manager.unwrap_data_key(
            key_row.wrapped_key_material,
            scope=scope_token_for_tenant(tenant.id),
            key_version=key_row.key_version,
            kek_generation=NEW_KEY_ID,
        )

        # A manager that only knows the previous key cannot unwrap it any more.
        old_only = ProtectionKeyManager(primary_key=OLD_KEY, key_id=OLD_KEY_ID)
        with pytest.raises(SecretProtectionError):
            old_only.unwrap_data_key(
                key_row.wrapped_key_material,
                scope=scope_token_for_tenant(tenant.id),
                key_version=key_row.key_version,
                kek_generation=NEW_KEY_ID,
            )

    async def test_kek_rotation_records_platform_audit(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        await _seed_key_row(db_session, tenant.id)

        await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_master_key(db_session)

        event = (
            await execute_unscoped(
                db_session,
                select(TenantAuditEvent).where(
                    TenantAuditEvent.tenant_id.is_(None),
                    TenantAuditEvent.event_type
                    == TenantAuditEventType.secret_rotation,
                ),
            )
        ).scalars().first()
        assert event is not None
        assert event.target_resource == "secret-rotation:platform"
        assert event.detail["operation"] == OPERATION_KEK
        assert event.detail["to_generation"] == NEW_KEY_ID
        assert OLD_KEY not in str(event.detail)
        assert NEW_KEY not in str(event.detail)

    async def test_second_run_is_idempotent(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        await _seed_key_row(db_session, tenant.id)

        service = RotationService(key_manager=manager, key_store=store, commit=False)
        first = await service.rotate_master_key(db_session)
        assert first.reencrypted_records == 1

        second = await service.rotate_master_key(db_session)
        assert second.reencrypted_records == 0
        assert second.status == KeyRotationStatus.completed.value

    async def test_dry_run_writes_nothing(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        key_row, _ = await _seed_key_row(db_session, tenant.id)
        before = key_row.wrapped_key_material

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_master_key(db_session, dry_run=True)

        assert result.dry_run is True
        assert result.total_records == 1
        await db_session.refresh(key_row)
        assert key_row.wrapped_key_material == before
        assert key_row.external_key_generation == OLD_KEY_ID
        runs = (
            await execute_unscoped(db_session, select(KeyRotationRun))
        ).scalars().all()
        assert runs == []

    async def test_missing_previous_key_is_refused(self, db_session):
        manager = ProtectionKeyManager(primary_key=NEW_KEY, key_id=NEW_KEY_ID)
        with pytest.raises(RotationPreconditionError):
            await RotationService(
                key_manager=manager,
                key_store=TenantKeyStore(manager),
                commit=False,
            ).rotate_master_key(db_session)

    async def test_one_running_run_per_scope_is_enforced(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        db_session.add(
            KeyRotationRun(
                id=uuid.uuid4(),
                scope=KeyRotationScope.platform_key,
                status=KeyRotationStatus.running,
                started_at=datetime.now(timezone.utc),
            )
        )
        await db_session.flush()

        with pytest.raises(RotationInProgressError):
            await RotationService(
                key_manager=manager, key_store=store, commit=False
            ).rotate_master_key(db_session)


class TestTenantDataKeyRotation:
    async def test_rotation_records_tenant_scoped_audit(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        _, data_key = await _seed_key_row(db_session, tenant.id)

        config = _model_config(tenant.id, "")
        ctx = _context(tenant.id, config.id)
        config.encrypted_api_key = _seal(SENTINELS[0], ctx, data_key)
        db_session.add(config)
        await db_session.flush()

        await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(db_session, tenant_id=tenant.id)

        event = (
            await execute_unscoped(
                db_session,
                select(TenantAuditEvent).where(
                    TenantAuditEvent.tenant_id == tenant.id,
                    TenantAuditEvent.event_type
                    == TenantAuditEventType.secret_rotation,
                ),
            )
        ).scalars().first()
        assert event is not None
        assert event.detail["operation"] == "tenant_data_key_rotation"
        assert event.detail["from_key_version"] == 1
        assert event.detail["to_key_version"] == 2
        assert scope_token_for_tenant(tenant.id) in event.detail["scope"]
        # No secret material in the audit detail.
        assert SENTINELS[0] not in str(event.detail)

    async def test_reads_work_while_rotation_in_progress_and_resume_completes(
        self, db_session
    ):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        service = _cipher_service(store, manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        _, data_key = await _seed_key_row(db_session, tenant.id)

        configs = []
        for sentinel in SENTINELS:
            # Bind the envelope to the record id we actually persist.
            config = _model_config(tenant.id, "")
            ctx = _context(tenant.id, config.id)
            config.encrypted_api_key = _seal(sentinel, ctx, data_key)
            db_session.add(config)
            configs.append((config, sentinel))
        await db_session.flush()

        # Begin a rotation the way an interrupted run would have: the new
        # generation is active, the previous one is `rotating`.
        new_key, previous_version = await store.begin_rotation(tenant.id, db_session)
        assert previous_version == 1

        # Zero-downtime: unprocessed envelopes on the old generation still
        # decrypt while the rotation is in progress.
        for config, sentinel in configs:
            assert (
                await service.decrypt(
                    config.encrypted_api_key, _context(tenant.id, config.id), db_session
                )
                == sentinel
            )

        # Simulate the interruption: the first row (primary-key order) was
        # already converted and the cursor persisted after it; the rest were
        # not processed.
        first_config, first_sentinel = min(configs, key=lambda pair: pair[0].id)
        first_config.encrypted_api_key = _seal(
            first_sentinel,
            _context(tenant.id, first_config.id),
            new_key.data_key,
            version=new_key.key_version,
            generation=new_key.key_generation,
        )
        run = KeyRotationRun(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            data_key_id=new_key.key_row_id,
            scope=KeyRotationScope.tenant_data_key,
            status=KeyRotationStatus.running,
            from_key_version=previous_version,
            to_key_version=new_key.key_version,
            total_records=len(configs),
            processed_records=1,
            resume_cursor=json.dumps(
                {
                    "location": "model_configs.encrypted_api_key",
                    "last_id": str(first_config.id),
                }
            ),
            started_at=datetime.now(timezone.utc),
        )
        db_session.add(run)
        await db_session.flush()

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(
            db_session, tenant_id=tenant.id, resume=True
        )

        assert result.status == KeyRotationStatus.completed.value
        assert result.processed_records == len(configs)  # no double work
        assert result.reencrypted_records == len(configs) - 1

        # Every row is now on the new generation and plaintext is unchanged.
        for config, sentinel in configs:
            await db_session.refresh(config)
            envelope = EnvelopeCipher.parse(config.encrypted_api_key)
            assert envelope.data_key_version == new_key.key_version
            assert (
                await service.decrypt(
                    config.encrypted_api_key, _context(tenant.id, config.id), db_session
                )
                == sentinel
            )

        # Previous generation retired only after full conversion.
        previous = (
            await execute_unscoped(
                db_session,
                select(TenantDataKey).where(
                    TenantDataKey.tenant_id == tenant.id,
                    TenantDataKey.key_version == previous_version,
                ),
            )
        ).scalar_one()
        await db_session.refresh(previous)
        assert previous.status is TenantDataKeyStatus.retired
        assert result.retired_previous is True

    async def test_resume_after_completion_is_refused(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        await _seed_key_row(db_session, tenant.id)

        service = RotationService(key_manager=manager, key_store=store, commit=False)
        await service.rotate_tenant_data_key(db_session, tenant_id=tenant.id)

        with pytest.raises(RotationPreconditionError):
            await service.rotate_tenant_data_key(
                db_session, tenant_id=tenant.id, resume=True
            )

    async def test_second_start_is_rejected(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        await _seed_key_row(db_session, tenant.id)
        db_session.add(
            KeyRotationRun(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                scope=KeyRotationScope.tenant_data_key,
                status=KeyRotationStatus.running,
                started_at=datetime.now(timezone.utc),
            )
        )
        await db_session.flush()

        with pytest.raises(RotationInProgressError):
            await RotationService(
                key_manager=manager, key_store=store, commit=False
            ).rotate_tenant_data_key(db_session, tenant_id=tenant.id)

    async def test_failure_is_attributed_to_tenant_and_scope(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        service = _cipher_service(store, manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        _, data_key = await _seed_key_row(db_session, tenant.id)

        # A well-formed envelope bound to a DIFFERENT record id: decrypting it
        # for this row fails AAD verification.
        config = _model_config(tenant.id, "")
        wrong_ctx = _context(tenant.id, uuid.uuid4())
        config.encrypted_api_key = _seal(SENTINELS[0], wrong_ctx, data_key)
        db_session.add(config)
        await db_session.flush()

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(db_session, tenant_id=tenant.id)

        assert result.status == KeyRotationStatus.failed.value
        assert result.failed_records == 1
        scope_token = scope_token_for_tenant(tenant.id)
        assert scope_token in (result.last_error or "")
        assert result.retired_previous is False
        run = (
            await execute_unscoped(
                db_session,
                select(KeyRotationRun).where(
                    KeyRotationRun.tenant_id == tenant.id,
                    KeyRotationRun.scope == KeyRotationScope.tenant_data_key,
                ),
            )
        ).scalars().first()
        assert run is not None
        assert run.tenant_id == tenant.id
        assert run.status is KeyRotationStatus.failed

    async def test_dry_run_writes_nothing(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        service = _cipher_service(store, manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        _, data_key = await _seed_key_row(
            db_session, tenant.id, status=TenantDataKeyStatus.retired
        )
        # A newer active generation exists, but the stored value is still on v1:
        # this is exactly what a dry run must count without touching.
        await _seed_key_row(db_session, tenant.id, key_version=2)

        config = _model_config(tenant.id, "")
        ctx = _context(tenant.id, config.id)
        config.encrypted_api_key = _seal(SENTINELS[0], ctx, data_key)
        db_session.add(config)
        await db_session.flush()
        before = config.encrypted_api_key

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(db_session, tenant_id=tenant.id, dry_run=True)

        assert result.dry_run is True
        assert result.total_records == 1
        await db_session.refresh(config)
        assert config.encrypted_api_key == before
        keys = (
            await execute_unscoped(
                db_session,
                select(TenantDataKey).where(TenantDataKey.tenant_id == tenant.id),
            )
        ).scalars().all()
        assert len(keys) == 2
        assert {key.status for key in keys} == {
            TenantDataKeyStatus.active,
            TenantDataKeyStatus.retired,
        }
        runs = (
            await execute_unscoped(db_session, select(KeyRotationRun))
        ).scalars().all()
        assert runs == []

    async def test_dry_run_does_not_create_a_missing_key(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(db_session, tenant_id=tenant.id, dry_run=True)

        assert result.total_records == 0
        keys = (
            await execute_unscoped(
                db_session,
                select(TenantDataKey).where(TenantDataKey.tenant_id == tenant.id),
            )
        ).scalars().all()
        assert keys == []

    async def test_plaintext_values_never_change(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        service = _cipher_service(store, manager)
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()
        _, data_key = await _seed_key_row(db_session, tenant.id)

        config = _model_config(tenant.id, "")
        ctx = _context(tenant.id, config.id)
        config.encrypted_api_key = _seal(SENTINELS[0], ctx, data_key)
        db_session.add(config)
        await db_session.flush()

        await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(db_session, tenant_id=tenant.id)

        await db_session.refresh(config)
        assert (
            await service.decrypt(
                config.encrypted_api_key, _context(tenant.id, config.id), db_session
            )
            == SENTINELS[0]
        )

    async def test_platform_scope_rotation(self, db_session):
        manager = _rotating_manager()
        store = TenantKeyStore(manager)
        service = _cipher_service(store, manager)
        _, data_key = await _seed_key_row(db_session, None)

        config = _model_config(None, "")
        ctx = _context(None, config.id)
        config.encrypted_api_key = _seal(SENTINELS[1], ctx, data_key)
        db_session.add(config)
        await db_session.flush()

        result = await RotationService(
            key_manager=manager, key_store=store, commit=False
        ).rotate_tenant_data_key(db_session, tenant_id=None)

        assert result.status == KeyRotationStatus.completed.value
        assert result.reencrypted_records == 1
        await db_session.refresh(config)
        envelope = EnvelopeCipher.parse(config.encrypted_api_key)
        assert envelope.is_platform_scope
        assert (
            await service.decrypt(
                config.encrypted_api_key, _context(None, config.id), db_session
            )
            == SENTINELS[1]
        )
