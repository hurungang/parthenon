"""Repository for the singleton platform email integration.

All async DB access for the integration and its per-key property rows lives
here.  The repository **never encrypts and never commits**: encryption is the
service layer's responsibility (see
:mod:`app.services.email.platform_email_secrets`) and the caller owns the
transaction.

Property reconciliation is deliberately explicit about secret preservation: a
key absent from the incoming map is deleted, except an *omitted secret key*
whose stored row is left untouched so "leave the credential blank to keep it"
can never destroy the credential.
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.platform_email_integration import (
    PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY,
    PlatformEmailIntegration,
    PlatformEmailIntegrationProperty,
    PlatformEmailProviderFamily,
)


class PlatformEmailIntegrationRepository:
    """Encapsulates the platform email integration's async DB operations."""

    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    # ── Integration ──────────────────────────────────────────────────────────

    async def get_integration(
        self,
        *,
        with_properties: bool = True,
    ) -> PlatformEmailIntegration | None:
        """Load the singleton integration (and, by default, its properties)."""
        stmt = select(PlatformEmailIntegration).where(
            PlatformEmailIntegration.singleton_key
            == PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY
        )
        if with_properties:
            stmt = stmt.options(
                selectinload(PlatformEmailIntegration.properties)
            )
        # Force fresh column values: the health facts are written with Core
        # UPDATEs (and writes may be flushed without expiring the identity map),
        # so a settings read must not serve a stale last-success/test time.
        stmt = stmt.execution_options(populate_existing=True)
        result = await self._db.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert_integration(
        self,
        *,
        provider_family: PlatformEmailProviderFamily,
        sender_address: str,
        sender_name: str | None,
        enabled: bool,
        updated_by_id: uuid.UUID | None = None,
        reset_health: bool = False,
    ) -> PlatformEmailIntegration:
        """Create or update the singleton's non-secret facts.

        A second call updates the same row (the singleton sentinel makes a
        second addressable integration impossible).  ``reset_health`` clears
        the write-through health facts so a configuration change can never
        inherit a previous ``working`` claim.
        """
        integration = await self.get_integration(with_properties=False)
        if integration is None:
            integration = PlatformEmailIntegration(
                singleton_key=PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY,
                provider_family=provider_family,
                sender_address=sender_address,
                sender_name=sender_name,
                enabled=enabled,
                updated_by_id=updated_by_id,
            )
            self._db.add(integration)
        else:
            integration.provider_family = provider_family
            integration.sender_address = sender_address
            integration.sender_name = sender_name
            integration.enabled = enabled
            integration.updated_by_id = updated_by_id
            if reset_health:
                integration.last_tested_at = None
                integration.last_success_at = None
                integration.last_failure_at = None
                integration.last_failure_reason = None
        await self._db.flush()
        return integration

    async def set_enabled(
        self,
        integration: PlatformEmailIntegration,
        enabled: bool,
        *,
        updated_by_id: uuid.UUID | None = None,
    ) -> PlatformEmailIntegration:
        """Flip the operator switch without touching the configuration."""
        integration.enabled = enabled
        integration.updated_by_id = updated_by_id
        await self._db.flush()
        return integration

    async def delete_integration(
        self, integration: PlatformEmailIntegration
    ) -> None:
        """Delete the integration and cascade its properties.

        The caller passes the already-loaded row (with properties loaded) so
        the ORM cascade does not trigger an async lazy load; the FK's
        ``ON DELETE CASCADE`` is the database-level safety net.
        """
        await self._db.delete(integration)
        await self._db.flush()

    # ── Properties ───────────────────────────────────────────────────────────

    async def list_properties(
        self, integration_id: uuid.UUID
    ) -> list[PlatformEmailIntegrationProperty]:
        """Every property row for one integration."""
        result = await self._db.execute(
            select(PlatformEmailIntegrationProperty).where(
                PlatformEmailIntegrationProperty.integration_id == integration_id
            )
        )
        return list(result.scalars().all())

    async def replace_properties(
        self,
        integration: PlatformEmailIntegration,
        *,
        encrypted_values: Mapping[str, str],
        incoming_keys: set[str],
        secret_keys: set[str],
        record_ids: Mapping[str, uuid.UUID] | None = None,
    ) -> None:
        """Reconcile the property row set for one save.

        Rules (binding):
        * a key absent from ``incoming_keys`` is deleted, **except** an
          omitted secret key (a member of ``secret_keys``) whose stored row is
          preserved untouched;
        * a key present in ``incoming_keys`` but without an encrypted value is
          preserved (defensive; the service treats a blank credential as
          omitted);
        * every other supplied key is inserted or rewritten with its
          pre-encrypted value, with ``is_secret`` reflecting ``secret_keys``.

        ``record_ids`` lets the caller pre-assign a row id so the value can be
        AAD-bound to that id before the insert is flushed.
        """
        existing = {
            prop.key: prop
            for prop in await self.list_properties(integration.id)
        }
        ids = record_ids or {}

        for key in incoming_keys:
            encrypted = encrypted_values.get(key)
            if encrypted is None:
                # Nothing to write — keep any stored value (e.g. an omitted
                # credential).  Deleting here would silently destroy it.
                continue
            prop = existing.get(key)
            if prop is None:
                self._db.add(
                    PlatformEmailIntegrationProperty(
                        id=ids.get(key),
                        integration_id=integration.id,
                        key=key,
                        encrypted_value=encrypted,
                        is_secret=key in secret_keys,
                    )
                )
            else:
                prop.encrypted_value = encrypted
                prop.is_secret = key in secret_keys

        preserved = set(secret_keys)
        for key, prop in existing.items():
            if key in incoming_keys or key in preserved:
                continue
            await self._db.delete(prop)

        await self._db.flush()
