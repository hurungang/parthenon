"""Canonical secret registry tests.

Asserts the registry is complete, internally consistent, and matches the real
SQLAlchemy schema: every entry resolves to a live table/column on the declared
model, every credential-shaped column on a known secret-bearing table is
registered, and one-way hashed credentials are never classed as envelope
protected.
"""
from __future__ import annotations

import re

import pytest

import app.db.models  # noqa: F401  — registers every mapper / table
from app.core.secret_registry import (
    DEFAULT_SECRET_REGISTRY,
    SECRET_LOCATIONS,
    SecretLocation,
    SecretProtectionClass,
    SecretRegistry,
    SecretScopeOwner,
    build_secret_context,
    get_secret_location,
    iter_secret_locations,
)
from app.db.session import Base

#: Column names that look like credentials and therefore demand registration.
CREDENTIAL_COLUMN_PATTERN = re.compile(
    r"(encrypted_|secret|password|credential|_hash$)", re.IGNORECASE
)

#: Credential-shaped columns that are explicitly NOT secrets (flags and
#: non-secret credential declarations), documented per entry.
NON_SECRET_CREDENTIAL_SHAPED_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        # Disclosure flag: is_secret governs API disclosure, not storage.
        ("channel_properties", "is_secret"),
        ("platform_email_integration_properties", "is_secret"),
        # Session credential shape/declaration metadata (no secret values).
        ("mcp_sessions", "credential_config"),
        ("mcp_sessions", "credential_requirement"),
        # Password-rotation metadata: a version counter and invalidation
        # timestamps that accompany the hashed password, never credential
        # material and never reversible.
        ("platform_users", "credential_version"),
        ("platform_users", "password_changed_at"),
        ("platform_users", "credential_invalidated_at"),
    }
)

REGISTRY_TABLES = frozenset(location.table for location in SECRET_LOCATIONS)


def _unregistered_credential_columns(
    columns_by_table: dict[str, list[str]],
    registry: SecretRegistry,
) -> list[str]:
    """Return ``table.column`` names that look secret but are not registered."""
    problems: list[str] = []
    for table, columns in columns_by_table.items():
        for column in columns:
            if not CREDENTIAL_COLUMN_PATTERN.search(column):
                continue
            if (table, column) in NON_SECRET_CREDENTIAL_SHAPED_COLUMNS:
                continue
            if registry.get(table, column) is None:
                problems.append(f"{table}.{column}")
    return problems


def _schema_columns() -> dict[str, list[str]]:
    return {
        table_name: [column.name for column in table.columns]
        for table_name, table in Base.metadata.tables.items()
        if table_name in REGISTRY_TABLES
    }


def _registry_resolution_problems(
    locations: tuple[SecretLocation, ...] | list[SecretLocation],
) -> list[str]:
    """Return problems where a registered location has no matching model/column."""
    mappers_by_table = {
        mapper.local_table.name: mapper.class_
        for mapper in Base.registry.mappers
        if mapper.local_table is not None
    }
    problems: list[str] = []
    for location in locations:
        mapper = mappers_by_table.get(location.table)
        if mapper is None:
            problems.append(f"{location.name}: {location.table} is not a mapped table")
            continue
        if mapper.__name__ != location.model:
            problems.append(
                f"{location.name}: {location.table} is mapped by {mapper.__name__}, "
                f"registry says {location.model}"
            )
        if location.column not in mapper.__table__.columns:
            problems.append(
                f"{location.name}: {location.model}.{location.column} does not exist"
            )
    return problems


class TestRegistryContents:
    """Static completeness and classification of the registry."""

    def test_registry_has_expected_inventory(self) -> None:
        envelope = DEFAULT_SECRET_REGISTRY.envelope_locations()
        hashed = DEFAULT_SECRET_REGISTRY.hashed_locations()
        assert len(envelope) == 11
        assert len(hashed) == 4
        assert len(envelope) + len(hashed) == len(SECRET_LOCATIONS)

    def test_every_entry_has_required_fields(self) -> None:
        for location in SECRET_LOCATIONS:
            assert isinstance(location, SecretLocation)
            assert location.name.strip()
            assert location.table.strip()
            assert location.column.strip()
            assert location.model.strip()
            assert location.aad_location_key == f"{location.table}.{location.column}"
            assert isinstance(location.scope_owner, SecretScopeOwner)
            assert isinstance(location.protection, SecretProtectionClass)

    def test_names_and_locations_are_unique(self) -> None:
        names = [location.name for location in SECRET_LOCATIONS]
        assert len(names) == len(set(names))
        locations = [(location.table, location.column) for location in SECRET_LOCATIONS]
        assert len(locations) == len(set(locations))

    def test_duplicate_location_is_rejected(self) -> None:
        duplicate = SECRET_LOCATIONS[0]
        with pytest.raises(ValueError):
            SecretRegistry([duplicate, duplicate])

    def test_mismatched_aad_location_key_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            SecretLocation(
                name="bad",
                table="t",
                column="c",
                model="M",
                scope_owner=SecretScopeOwner.tenant,
                protection=SecretProtectionClass.envelope,
                aad_location_key="wrong.key",
            )

    def test_hashed_classes_are_never_envelope_protected(self) -> None:
        hashed = DEFAULT_SECRET_REGISTRY.hashed_locations()
        assert {location.name for location in hashed} == {
            "platform_user_password_credential",
            "agent_api_key_hash",
            "agent_client_key_hash",
            "tenant_invitation_token_hash",
        }
        for location in hashed:
            assert location.is_hashed
            assert not location.is_envelope_protected
            assert location.protection is SecretProtectionClass.hashed

    def test_envelope_classes_are_reversible(self) -> None:
        for location in DEFAULT_SECRET_REGISTRY.envelope_locations():
            assert location.is_envelope_protected
            assert not location.is_hashed

    def test_expected_scope_owners(self) -> None:
        owners = {
            (location.table, location.column): location.scope_owner
            for location in SECRET_LOCATIONS
        }
        # Sessions and channel properties inherit scope from their parent row.
        assert owners[("mcp_sessions", "encrypted_credentials")] is SecretScopeOwner.via_parent
        assert (
            owners[("mcp_sessions", "encrypted_oauth_client_secret")]
            is SecretScopeOwner.via_parent
        )
        assert (
            owners[("channel_properties", "encrypted_value")]
            is SecretScopeOwner.via_parent
        )
        # Platform users are platform-level; everything else is tenant-owned.
        assert (
            owners[("platform_users", "password_credential")]
            is SecretScopeOwner.platform
        )
        assert owners[("mcp_servers", "encrypted_oauth_client_secret")] is SecretScopeOwner.tenant
        assert owners[("model_configs", "encrypted_api_key")] is SecretScopeOwner.tenant
        assert (
            owners[("system_one_provider_configs", "encrypted_api_key")]
            is SecretScopeOwner.tenant
        )
        assert (
            owners[("identity_provider_configs", "encrypted_client_secret")]
            is SecretScopeOwner.tenant
        )
        for column in ("access_token", "refresh_token", "encrypted_refresh_token"):
            assert owners[("agent_identities", column)] is SecretScopeOwner.tenant

    def test_helpers(self) -> None:
        location = get_secret_location("model_configs", "encrypted_api_key")
        assert location is not None
        assert location.name == "model_provider_api_key"
        assert get_secret_location("model_configs", "api_base_url") is None
        assert len(iter_secret_locations()) == len(SECRET_LOCATIONS)
        assert len(iter_secret_locations(SecretProtectionClass.hashed)) == len(
            DEFAULT_SECRET_REGISTRY.hashed_locations()
        )


class TestBuildSecretContext:
    """The only supported way to build an AAD context rejects bad locations."""

    def test_registered_envelope_location_builds_a_context(self) -> None:
        context = build_secret_context(
            "model_configs", "encrypted_api_key", "record-1", None
        )
        assert context.location_key == "model_configs.encrypted_api_key"
        assert context.record_id == "record-1"
        assert context.scope_token == "p"

    def test_unregistered_location_is_rejected(self) -> None:
        with pytest.raises(KeyError):
            build_secret_context(
                "model_configs", "api_base_url", "record-1", None
            )

    def test_hashed_location_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            build_secret_context("platform_users", "password_credential", "u1", None)


class TestPlatformEmailLocation:
    """The platform-scoped (tenant-less) integration credential location."""

    def test_integration_property_is_a_platform_envelope_location(self) -> None:
        location = DEFAULT_SECRET_REGISTRY.require(
            "platform_email_integration_properties", "encrypted_value"
        )
        assert location.protection is SecretProtectionClass.envelope
        assert location.scope_owner is SecretScopeOwner.platform
        assert location.model == "PlatformEmailIntegrationProperty"
        assert (
            location.aad_location_key
            == "platform_email_integration_properties.encrypted_value"
        )

    def test_integration_property_builds_a_null_tenant_context(self) -> None:
        context = build_secret_context(
            "platform_email_integration_properties",
            "encrypted_value",
            "property-1",
            None,
        )
        # Platform scope token, no tenant id.
        assert context.tenant_id is None
        assert context.scope_token == "p"

    def test_registry_has_no_duplicate_platform_locations(self) -> None:
        keys = [
            (location.table, location.column) for location in SECRET_LOCATIONS
        ]
        assert len(keys) == len(set(keys))
        # Constructing the registry repeats the duplicate check and must not raise.
        SecretRegistry(SECRET_LOCATIONS)

    def test_only_the_property_value_is_envelope_protected(self) -> None:
        table = Base.metadata.tables["platform_email_integration_properties"]
        envelope_columns = {
            location.column
            for location in DEFAULT_SECRET_REGISTRY.all()
            if location.table == "platform_email_integration_properties"
        }
        assert envelope_columns == {"encrypted_value"}
        assert "is_secret" in table.columns  # disclosure flag, not secret material

    def test_verification_digest_is_not_envelope_protected(self) -> None:
        """A verification token digest is one-way hashed; it must never be
        decryptable.  The registry either omits it or classes it ``hashed``."""
        digest_location = DEFAULT_SECRET_REGISTRY.get(
            "email_verification_requests", "token_digest"
        )
        if digest_location is not None:
            assert digest_location.protection is SecretProtectionClass.hashed
        # Whatever the registry records, the digest column is not envelope
        # protected: building an envelope context for it must fail.
        with pytest.raises((KeyError, ValueError)):
            build_secret_context(
                "email_verification_requests", "token_digest", "r1", None
            )


class TestRegistryMatchesSchema:
    """Cross-checks the registry against the real SQLAlchemy metadata."""

    def test_every_entry_resolves_to_model_column(self) -> None:
        assert _registry_resolution_problems(SECRET_LOCATIONS) == []

    def test_guard_detects_entry_pointing_at_missing_model_or_column(self) -> None:
        """The cross-check fails when a registry entry is stale."""
        missing_column = SecretLocation(
            name="stale_column",
            table="model_configs",
            column="encrypted_removed_key",
            model="ModelConfig",
            scope_owner=SecretScopeOwner.tenant,
            protection=SecretProtectionClass.envelope,
            aad_location_key="model_configs.encrypted_removed_key",
        )
        missing_table = SecretLocation(
            name="stale_table",
            table="no_such_secret_table",
            column="encrypted_api_key",
            model="NoSuchModel",
            scope_owner=SecretScopeOwner.tenant,
            protection=SecretProtectionClass.envelope,
            aad_location_key="no_such_secret_table.encrypted_api_key",
        )
        problems = _registry_resolution_problems([missing_column, missing_table])
        assert len(problems) == 2
        assert any("encrypted_removed_key" in problem for problem in problems)
        assert any("no_such_secret_table" in problem for problem in problems)

    def test_no_unregistered_credential_column_on_secret_tables(self) -> None:
        problems = _unregistered_credential_columns(
            _schema_columns(), DEFAULT_SECRET_REGISTRY
        )
        assert problems == [], (
            "credential-shaped columns must be registered in "
            f"app/core/secret_registry.py: {problems}"
        )

    def test_guard_detects_synthetic_unregistered_column(self) -> None:
        """The guard fails when a new secret column appears without registration."""
        # A throwaway table definition stands in for a model that gained a new
        # secret-bearing column without a registry entry.
        from sqlalchemy import Column, MetaData, String, Table

        metadata = MetaData()
        Table(
            "model_configs",
            metadata,
            Column("encrypted_synthetic_new_secret", String(255)),
        )
        synthetic = {
            table.name: [column.name for column in table.columns]
            for table in metadata.tables.values()
        }
        problems = _unregistered_credential_columns(
            synthetic, DEFAULT_SECRET_REGISTRY
        )
        assert problems == ["model_configs.encrypted_synthetic_new_secret"]
