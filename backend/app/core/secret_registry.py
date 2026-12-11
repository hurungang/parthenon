"""Canonical registry of every secret-bearing storage location.

This module is the **single source of truth** for secret protection work in
Control Center: audits, backfill, rotation, and structural tests all enumerate
locations from here. It is deliberately *data only*:

* no cryptography, no key material;
* no database access and no ORM model imports (import-safe from anywhere);
* every entry is a frozen, strongly typed :class:`SecretLocation` record.

Two protection classes exist:

``envelope``
    A reversibly protected value stored as a self-describing envelope
    (``phnv1$...``) under the owning tenant's (or the platform scope's)
    data key. See :mod:`app.core.secret_envelope`.

``hashed``
    A one-way credential hash. These are **never** encrypted, never
    reversible, and never decryptable by the platform. They are registered so
    audits and structural tests can assert they stay hashed.

Entries are verified against the SQLAlchemy models in ``backend/app/db/models``
and against the inventory in
``docs/changes/encrypt-tenant-secrets/data-model.md``.
"""
from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass
from typing import Iterator, Sequence


class SecretProtectionClass(str, enum.Enum):
    """How the value at a location is protected at rest."""

    #: Reversibly protected: AAD-bound AES-256-GCM envelope.
    envelope = "envelope"
    #: One-way hash: never encrypted and never reversible.
    hashed = "hashed"


class SecretScopeOwner(str, enum.Enum):
    """Where the tenant (or platform) scope for a location comes from.

    ``tenant``
        The owning model carries a direct ``tenant_id`` column.
    ``platform``
        The value is platform-level (no tenant can own it).
    ``via_parent``
        The owning model has no ``tenant_id``; scope is inherited from the
        parent record (for example an MCP session's tenant comes from its
        server, a channel property's from its channel).
    """

    tenant = "tenant"
    platform = "platform"
    via_parent = "via_parent"


@dataclass(frozen=True, slots=True)
class SecretLocation:
    """One secret-bearing table column.

    Attributes
    ----------
    name:
        Stable logical name used by audits, backfill cursors, and CLI output.
    table:
        Database table name.
    column:
        Column holding the secret or its protected representation.
    model:
        Owning SQLAlchemy model class name (string; keeps this module
        import-safe without touching the ORM).
    scope_owner:
        How the tenant/platform protection scope is resolved.
    protection:
        Protection class for the column.
    aad_location_key:
        Stable location key bound into the AAD tuple for envelope-protected
        locations (``"<table>.<column>"``). Ignored for hashed locations but
        kept populated so every entry has the same shape.
    """

    name: str
    table: str
    column: str
    model: str
    scope_owner: SecretScopeOwner
    protection: SecretProtectionClass
    aad_location_key: str

    def __post_init__(self) -> None:
        for field_name in ("name", "table", "column", "model", "aad_location_key"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"SecretLocation.{field_name} must be a non-empty string"
                )
        expected_key = f"{self.table}.{self.column}"
        if self.aad_location_key != expected_key:
            raise ValueError(
                "SecretLocation.aad_location_key must equal '<table>.<column>' "
                f"(expected {expected_key!r})"
            )

    @property
    def is_envelope_protected(self) -> bool:
        """True when the value must be stored as a tenant-bound envelope."""
        return self.protection is SecretProtectionClass.envelope

    @property
    def is_hashed(self) -> bool:
        """True when the value is a one-way hash that must never be encrypted."""
        return self.protection is SecretProtectionClass.hashed


#: The complete, authoritative registry. Order is grouped by protection class
#: (envelope-protected first, then one-way hashed) and stable for audit output.
SECRET_LOCATIONS: tuple[SecretLocation, ...] = (
    # ------------------------------------------------------------------
    # Envelope-protected secrets (reversible, tenant/platform scoped)
    # ------------------------------------------------------------------
    SecretLocation(
        name="mcp_session_credentials",
        table="mcp_sessions",
        column="encrypted_credentials",
        model="McpSession",
        scope_owner=SecretScopeOwner.via_parent,
        protection=SecretProtectionClass.envelope,
        aad_location_key="mcp_sessions.encrypted_credentials",
    ),
    SecretLocation(
        name="mcp_session_oauth_client_secret",
        table="mcp_sessions",
        column="encrypted_oauth_client_secret",
        model="McpSession",
        scope_owner=SecretScopeOwner.via_parent,
        protection=SecretProtectionClass.envelope,
        aad_location_key="mcp_sessions.encrypted_oauth_client_secret",
    ),
    SecretLocation(
        name="mcp_server_oauth_client_secret",
        table="mcp_servers",
        column="encrypted_oauth_client_secret",
        model="McpServer",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="mcp_servers.encrypted_oauth_client_secret",
    ),
    SecretLocation(
        name="model_provider_api_key",
        table="model_configs",
        column="encrypted_api_key",
        model="ModelConfig",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="model_configs.encrypted_api_key",
    ),
    SecretLocation(
        name="decision_provider_api_key",
        table="system_one_provider_configs",
        column="encrypted_api_key",
        model="SystemOneProviderConfig",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="system_one_provider_configs.encrypted_api_key",
    ),
    SecretLocation(
        name="identity_provider_client_secret",
        table="identity_provider_configs",
        column="encrypted_client_secret",
        model="IdentityProviderConfig",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="identity_provider_configs.encrypted_client_secret",
    ),
    SecretLocation(
        name="agent_identity_access_token",
        table="agent_identities",
        column="access_token",
        model="AgentIdentity",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="agent_identities.access_token",
    ),
    SecretLocation(
        name="agent_identity_refresh_token",
        table="agent_identities",
        column="refresh_token",
        model="AgentIdentity",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="agent_identities.refresh_token",
    ),
    SecretLocation(
        name="agent_identity_encrypted_refresh_token",
        table="agent_identities",
        column="encrypted_refresh_token",
        model="AgentIdentity",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.envelope,
        aad_location_key="agent_identities.encrypted_refresh_token",
    ),
    SecretLocation(
        name="notification_channel_property_value",
        table="channel_properties",
        column="encrypted_value",
        model="ChannelProperty",
        scope_owner=SecretScopeOwner.via_parent,
        protection=SecretProtectionClass.envelope,
        aad_location_key="channel_properties.encrypted_value",
    ),
    # Platform-scoped family: no tenant and no tenant parent. The integration
    # property value is bound to (platform scope, table, column, record id) and
    # decrypted only by Control Center at send time.
    SecretLocation(
        name="platform_email_integration_property_value",
        table="platform_email_integration_properties",
        column="encrypted_value",
        model="PlatformEmailIntegrationProperty",
        scope_owner=SecretScopeOwner.platform,
        protection=SecretProtectionClass.envelope,
        aad_location_key="platform_email_integration_properties.encrypted_value",
    ),
    # ------------------------------------------------------------------
    # One-way hashed credentials (asserted, never reversibly protected)
    # ------------------------------------------------------------------
    SecretLocation(
        name="platform_user_password_credential",
        table="platform_users",
        column="password_credential",
        model="PlatformUser",
        scope_owner=SecretScopeOwner.platform,
        protection=SecretProtectionClass.hashed,
        aad_location_key="platform_users.password_credential",
    ),
    SecretLocation(
        name="agent_api_key_hash",
        table="agent_api_keys",
        column="key_hash",
        model="AgentApiKey",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.hashed,
        aad_location_key="agent_api_keys.key_hash",
    ),
    SecretLocation(
        name="agent_client_key_hash",
        table="agent_clients",
        column="key_hash",
        model="AgentClient",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.hashed,
        aad_location_key="agent_clients.key_hash",
    ),
    SecretLocation(
        name="tenant_invitation_token_hash",
        table="tenant_invitations",
        column="token_hash",
        model="TenantInvitation",
        scope_owner=SecretScopeOwner.tenant,
        protection=SecretProtectionClass.hashed,
        aad_location_key="tenant_invitations.token_hash",
    ),
)


class SecretRegistry:
    """Immutable lookup wrapper around an ordered set of secret locations.

    A registry rejects duplicate ``(table, column)`` entries at construction so
    a copy/paste mistake cannot silently shadow a real location.
    """

    def __init__(self, locations: Sequence[SecretLocation] = SECRET_LOCATIONS) -> None:
        self._locations: tuple[SecretLocation, ...] = tuple(locations)
        by_location: dict[tuple[str, str], SecretLocation] = {}
        for location in self._locations:
            key = (location.table, location.column)
            if key in by_location:
                raise ValueError(
                    f"duplicate secret location registered for {location.table}."
                    f"{location.column}"
                )
            by_location[key] = location
        self._by_location = by_location

    def all(self) -> tuple[SecretLocation, ...]:
        """Every registered location, in stable order."""
        return self._locations

    def get(self, table: str, column: str) -> SecretLocation | None:
        """Return the registered location for ``table.column``, or ``None``."""
        return self._by_location.get((table, column))

    def require(self, table: str, column: str) -> SecretLocation:
        """Return the registered location or raise :class:`KeyError`."""
        location = self.get(table, column)
        if location is None:
            raise KeyError(f"{table}.{column} is not a registered secret location")
        return location

    def by_protection(
        self, protection: SecretProtectionClass
    ) -> tuple[SecretLocation, ...]:
        """All locations of one protection class."""
        return tuple(
            location
            for location in self._locations
            if location.protection is protection
        )

    def envelope_locations(self) -> tuple[SecretLocation, ...]:
        """Every reversibly protected location."""
        return self.by_protection(SecretProtectionClass.envelope)

    def hashed_locations(self) -> tuple[SecretLocation, ...]:
        """Every one-way hashed location."""
        return self.by_protection(SecretProtectionClass.hashed)

    def __iter__(self) -> Iterator[SecretLocation]:
        return iter(self._locations)

    def __len__(self) -> int:
        return len(self._locations)


#: Default registry built from :data:`SECRET_LOCATIONS`.
DEFAULT_SECRET_REGISTRY = SecretRegistry()


def get_secret_location(table: str, column: str) -> SecretLocation | None:
    """Module-level convenience lookup by table and column."""
    return DEFAULT_SECRET_REGISTRY.get(table, column)


def iter_secret_locations(
    protection: SecretProtectionClass | None = None,
) -> tuple[SecretLocation, ...]:
    """Iterate registered locations, optionally filtered by protection class."""
    if protection is None:
        return DEFAULT_SECRET_REGISTRY.all()
    return DEFAULT_SECRET_REGISTRY.by_protection(protection)


def build_secret_context(
    table: str,
    column: str,
    record_id: object,
    tenant_id: uuid.UUID | None,
):
    """Build the AAD :class:`~app.core.secret_envelope.SecretContext` for a
    registered envelope-protected location.

    Looks the location up in the canonical registry (so a typo in a table or
    column name fails loudly instead of silently binding to a wrong AAD
    tuple) and returns a context bound to
    ``(tenant or platform scope, table, column, record id)``.

    ``record_id`` is coerced to ``str`` so callers may pass a UUID or an
    already-stringified identifier. ``tenant_id=None`` selects the platform
    scope (used for rows with no tenant assignment).

    Raises:
        KeyError: when the location is not registered.
        ValueError: when the location is not envelope-protected.
    """
    from app.core.secret_envelope import SecretContext

    location = DEFAULT_SECRET_REGISTRY.require(table, column)
    if not location.is_envelope_protected:
        raise ValueError(
            f"{location.aad_location_key} is not an envelope-protected location"
        )
    return SecretContext(
        tenant_id=tenant_id,
        table=location.table,
        column=location.column,
        record_id=str(record_id),
    )
