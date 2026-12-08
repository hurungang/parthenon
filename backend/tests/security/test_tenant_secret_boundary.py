"""Tenant-boundary and cross-record reuse tests for envelope protection (8.3).

These tests prove the security property of the AAD binding on **persisted
rows** (real SQLite test schema, real AES-GCM — no mocked crypto):

* a ciphertext produced for tenant A does not decrypt as tenant B;
* a ciphertext copied to another record, column, or table fails verification;
* a platform-scope value does not decrypt in a tenant scope;
* adopting (re-protecting) a row makes it readable only under the new tenant.

Every failure must be a typed :class:`SecretBindingError` that never contains
the plaintext.
"""
from __future__ import annotations

import json
import uuid

import pytest

from app.core.credential_vault import get_vault
from app.core.secret_envelope import EnvelopeCipher, SecretBindingError
from app.core.secret_registry import build_secret_context
from app.db.models.agents import (
    AgentIdentity,
    AgentIdentityType,
    ModelConfig,
    ModelProvider,
)
from app.db.models.tenant import Tenant
from app.services.agents.model_config_service import ModelConfigService
from app.services.security.backfill_service import reprotect_value

SENTINEL = "sk-boundary-sentinel-secret-42"


@pytest.fixture(autouse=True)
def _fresh_vault_key_cache():
    """Isolate the process-wide unwrapped-data-key cache per test.

    Other suites in the same process may have cached a platform/tenant key
    created against a different engine; dropping the cache keeps each test
    bound to this suite's database.
    """
    from app.core.credential_vault import get_vault

    vault = get_vault()
    vault._key_store.invalidate_all()  # noqa: SLF001 — test isolation only
    yield
    vault._key_store.invalidate_all()  # noqa: SLF001 — test isolation only


async def _tenant(db, label: str) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Boundary {label} {uuid.uuid4().hex[:6]}",
        slug=f"boundary-{label}-{uuid.uuid4().hex[:8]}",
        is_system_tenant=False,
    )
    db.add(tenant)
    await db.flush()
    return tenant


async def _model_config(
    db, *, tenant_id: uuid.UUID | None, api_key: str
) -> ModelConfig:
    return await ModelConfigService().create_model_config(
        display_name=f"boundary-model-{uuid.uuid4().hex[:8]}",
        provider_type=ModelProvider.openai,
        api_base_url=None,
        api_key=api_key,
        enabled_models=[],
        db=db,
        tenant_id=tenant_id,
    )


def _context(config: ModelConfig):
    return build_secret_context(
        "model_configs", "encrypted_api_key", config.id, config.tenant_id
    )


class TestCrossTenantBoundary:
    async def test_tenant_a_ciphertext_does_not_decrypt_as_tenant_b(
        self, db_session
    ) -> None:
        tenant_a = await _tenant(db_session, "a")
        tenant_b = await _tenant(db_session, "b")
        config_a = await _model_config(
            db_session, tenant_id=tenant_a.id, api_key=SENTINEL
        )
        config_b = await _model_config(
            db_session, tenant_id=tenant_b.id, api_key="tenant-b-own-key"
        )
        # Move A's ciphertext onto B's row (same column, different tenant/record).
        config_b.encrypted_api_key = config_a.encrypted_api_key
        await db_session.flush()

        vault = get_vault()
        with pytest.raises(SecretBindingError) as excinfo:
            await vault.decrypt_scoped(
                config_b.encrypted_api_key, _context(config_b), db_session
            )
        assert SENTINEL not in str(excinfo.value)

        # The value is still valid for its true owner.
        assert (
            json.loads(
                await vault.decrypt_scoped(
                    config_a.encrypted_api_key, _context(config_a), db_session
                )
            )["api_key"]
            == SENTINEL
        )


class TestCrossRecordAndLocationBoundary:
    async def test_ciphertext_moved_to_another_record_fails(self, db_session) -> None:
        tenant = await _tenant(db_session, "record")
        original = await _model_config(
            db_session, tenant_id=tenant.id, api_key=SENTINEL
        )
        other = await _model_config(
            db_session, tenant_id=tenant.id, api_key="other-record-key"
        )
        other.encrypted_api_key = original.encrypted_api_key
        await db_session.flush()

        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                other.encrypted_api_key, _context(other), db_session
            )

    async def test_ciphertext_moved_to_another_column_and_table_fails(
        self, db_session
    ) -> None:
        tenant = await _tenant(db_session, "table")
        config = await _model_config(
            db_session, tenant_id=tenant.id, api_key=SENTINEL
        )
        identity = AgentIdentity(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name=f"boundary-identity-{uuid.uuid4().hex[:8]}",
            identity_type=AgentIdentityType.realm_user,
            realm_name="ai_agents",
            realm_username=f"boundary-user-{uuid.uuid4().hex[:8]}",
            access_token=config.encrypted_api_key,
        )
        db_session.add(identity)
        await db_session.flush()

        # Same tenant and record id would still differ by table/column.
        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                identity.access_token,
                build_secret_context(
                    "agent_identities", "access_token", identity.id, tenant.id
                ),
                db_session,
            )

    async def test_ciphertext_moved_to_another_column_same_table_fails(
        self, db_session
    ) -> None:
        from app.core.secret_envelope import SecretContext

        tenant = await _tenant(db_session, "column")
        config = await _model_config(
            db_session, tenant_id=tenant.id, api_key=SENTINEL
        )
        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                config.encrypted_api_key,
                # Same tenant and record, different column: the AAD tuple
                # differs even though the column is not a registered location.
                SecretContext(
                    tenant_id=tenant.id,
                    table="model_configs",
                    column="some_other_column",
                    record_id=str(config.id),
                ),
                db_session,
            )


class TestPlatformScopeBoundary:
    async def test_platform_value_does_not_decrypt_in_tenant_scope(
        self, db_session
    ) -> None:
        tenant = await _tenant(db_session, "platform")
        config = await _model_config(
            db_session, tenant_id=None, api_key=SENTINEL
        )
        assert EnvelopeCipher.parse(config.encrypted_api_key).is_platform_scope

        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                config.encrypted_api_key,
                build_secret_context(
                    "model_configs", "encrypted_api_key", config.id, tenant.id
                ),
                db_session,
            )

        # Its own platform scope still opens it.
        decrypted = await get_vault().decrypt_scoped(
            config.encrypted_api_key, _context(config), db_session
        )
        assert json.loads(decrypted)["api_key"] == SENTINEL


class TestAdoptionReprotection:
    async def test_reprotected_row_decrypts_only_under_new_tenant(
        self, db_session
    ) -> None:
        original_tenant = await _tenant(db_session, "old")
        adopting_tenant = await _tenant(db_session, "new")
        # A platform-scope row is what pre-tenancy / tenancy-off data looks like.
        config = await _model_config(db_session, tenant_id=None, api_key=SENTINEL)
        platform_context = _context(config)

        new_value, changed = await reprotect_value(
            config.encrypted_api_key,
            build_secret_context(
                "model_configs", "encrypted_api_key", config.id, adopting_tenant.id
            ),
            db_session,
        )
        assert changed is True
        config.encrypted_api_key = new_value
        # Adoption also re-homes the row to the adopting tenant.
        config.tenant_id = adopting_tenant.id
        await db_session.flush()

        # Readable under the adopting tenant...
        decrypted = await get_vault().decrypt_scoped(
            config.encrypted_api_key, _context(config), db_session
        )
        assert json.loads(decrypted)["api_key"] == SENTINEL
        assert EnvelopeCipher.parse(config.encrypted_api_key).tenant_id == (
            adopting_tenant.id
        )

        # ...and no longer under the platform (or any other) scope.
        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                config.encrypted_api_key, platform_context, db_session
            )
        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(
                config.encrypted_api_key,
                build_secret_context(
                    "model_configs",
                    "encrypted_api_key",
                    config.id,
                    original_tenant.id,
                ),
                db_session,
            )

    async def test_reprotect_is_idempotent(self, db_session) -> None:
        tenant = await _tenant(db_session, "idem")
        config = await _model_config(db_session, tenant_id=tenant.id, api_key=SENTINEL)
        context = _context(config)

        new_value, changed = await reprotect_value(
            config.encrypted_api_key, context, db_session
        )
        assert changed is False
        assert new_value == config.encrypted_api_key
