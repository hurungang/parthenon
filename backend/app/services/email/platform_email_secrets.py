"""Platform-scope encryption helpers for integration property values.

Every value in ``platform_email_integration_properties`` is envelope-encrypted
under the **platform scope** of the existing secret scheme — ``tenant_id=None``,
no tenant parent — and AAD-bound to ``(platform scope, table, column, record
id)``.  These helpers are the only place that names the protected location, so a
typo cannot silently bind to a wrong AAD tuple: :func:`build_secret_context`
raises when the location is unregistered.

The helpers never log plaintext, ciphertext or a value length.  Decryption is
the only place a credential becomes readable and is called at send time only
(inside :class:`~app.services.email.platform_mail_dispatcher.PlatformMailDispatcher`).
"""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.credential_vault import get_vault
from app.core.secret_registry import build_secret_context
from app.core.secret_envelope import SecretContext

#: Protected location of the integration property value.
PROPERTY_TABLE = "platform_email_integration_properties"
PROPERTY_COLUMN = "encrypted_value"


def integration_property_context(record_id: uuid.UUID) -> SecretContext:
    """AAD context for one property row (platform scope, no tenant)."""
    return build_secret_context(
        PROPERTY_TABLE,
        PROPERTY_COLUMN,
        record_id,
        None,
    )


async def encrypt_integration_property(
    plaintext: str,
    record_id: uuid.UUID,
    db: AsyncSession,
) -> str:
    """Encrypt one property value under the platform secret scope."""
    return await get_vault().encrypt_scoped(
        plaintext,
        integration_property_context(record_id),
        db,
    )


async def decrypt_integration_property(
    ciphertext: str,
    record_id: uuid.UUID,
    db: AsyncSession,
) -> str:
    """Decrypt one property value at send time only."""
    return await get_vault().decrypt_scoped(
        ciphertext,
        integration_property_context(record_id),
        db,
    )
