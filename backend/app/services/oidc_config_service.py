"""OIDC Config Service — CRUD, encryption, discovery validation, and audit logging.

Provides the authoritative API for managing ``IdentityProviderConfig`` entities.
All writes go through this service so that client secrets are encrypted at rest
and audit entries are created consistently.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.credential_vault import get_vault
from app.core.secret_registry import build_secret_context
from app.core.ssl_context import get_ssl_context
from app.db.models.identity_provider_config import IdentityProviderConfig
from app.db.models.identity_provider_config_audit import IdentityProviderConfigAudit
from app.db.models.identity_provider_setup_state import IdentityProviderSetupState

logger = logging.getLogger(__name__)

_VALID_SCOPES = {"user", "agent"}
_VALID_PROVIDER_TYPES = {"oidc_generic", "keycloak", "azure_entraid"}


def _client_secret_context(config_id: uuid.UUID, tenant_id: uuid.UUID | None):
    """AAD context for ``identity_provider_configs.encrypted_client_secret``."""
    return build_secret_context(
        "identity_provider_configs",
        "encrypted_client_secret",
        config_id,
        tenant_id,
    )


class OIDCConfigError(Exception):
    """Raised when an OIDC config operation fails business validation."""


async def _multi_tenancy_on(db: AsyncSession) -> bool:
    """Cached read of the platform tenancy switch."""
    from app.services.tenancy.platform_settings_service import (
        get_platform_settings_service,
    )
    return await get_platform_settings_service().is_multi_tenancy_enabled(db)


async def _root_tenant_id(db: AsyncSession) -> Optional[uuid.UUID]:
    """The ROOT tenant's id (``Tenant.is_system_tenant``), or ``None``."""
    from app.services.tenancy.root_tenant import get_root_tenant_id
    return await get_root_tenant_id(db)


class OIDCConfigService:
    """Full CRUD for ``IdentityProviderConfig``, with encryption and auditing.

    Per-tenant binding (multi-tenancy on): every operation accepts an
    optional ``tenant_id`` and addresses ONLY the provider config in that
    ``(tenant_id, scope)`` slot — a tenant admin can never read or write
    another tenant's provider config, and provider scope uniqueness is
    enforced per tenant.  With the switch off, the ROOT tenant's slots
    are addressed — the root tenant IS the default tenant (tenancy off
    = root only; never a legacy global/unfiltered lookup).
    """

    # ── Read ──────────────────────────────────────────────────────────────

    async def list_providers(
        self, db: AsyncSession, *, tenant_id: Optional[uuid.UUID] = None
    ) -> list[IdentityProviderConfig]:
        """Return configured identity providers, newest first.

        With multi-tenancy on and *tenant_id* set, ONLY that tenant's
        configs are returned.  Without a resolved tenant the result is
        EMPTY — the public login probe is tenant-resolved only; a
        request with no tenant context resolves no providers (the
        retired NULL-tenant shared slot is never read).

        With the switch OFF, the deployment IS the root tenant: ONLY
        the ROOT tenant's configs are returned — never the legacy
        unfiltered dump, never other tenants' rows, and not the
        NULL-tenant shared slot either (tenancy off = root only).
        """
        query = select(IdentityProviderConfig).order_by(
            IdentityProviderConfig.created_at.desc()
        )
        if await _multi_tenancy_on(db):
            if tenant_id is not None:
                query = query.where(IdentityProviderConfig.tenant_id == tenant_id)
            else:
                # No resolved tenant context (public login-page probe):
                # fail-closed — no tenant resolved = no providers.
                return []
        else:
            # Tenancy OFF: the ROOT tenant IS the default tenant — its
            # slots are the only ones that exist for identity resolution.
            root_id = await _root_tenant_id(db)
            if root_id is None:
                # Empty DB pre-seed (no root tenant adopted yet) — the
                # only rows that can exist are tenant-less seed rows.
                query = query.where(IdentityProviderConfig.tenant_id.is_(None))
            else:
                query = query.where(IdentityProviderConfig.tenant_id == root_id)
        result = await db.execute(query)
        return list(result.scalars().all())

    async def get_by_scope(
        self,
        db: AsyncSession,
        scope: str,
        *,
        tenant_id: Optional[uuid.UUID] = None,
    ) -> Optional[IdentityProviderConfig]:
        """Return the config for *scope* (``user`` or ``agent``), or ``None``.

        With multi-tenancy on, the exact ``(tenant_id, scope)`` slot is
        addressed — ``tenant_id=None`` resolves NOTHING (the retired
        NULL-tenant shared slot is never read; callers must resolve a
        tenant first).  With the switch off, the ROOT tenant's
        ``(root_id, scope)`` slot is addressed — never a legacy
        unfiltered/global lookup (tenancy off = root only).  ``None``
        when the root tenant is absent (empty DB pre-seed).
        """
        _validate_scope(scope)
        query = select(IdentityProviderConfig).where(
            IdentityProviderConfig.provider_scope == scope
        )
        if await _multi_tenancy_on(db):
            if tenant_id is None:
                # No tenant resolved → no slot addressed → no provider.
                return None
            query = query.where(IdentityProviderConfig.tenant_id == tenant_id)
        else:
            root_id = await _root_tenant_id(db)
            if root_id is None:
                # Empty DB pre-seed — no root slot exists yet.
                return None
            query = query.where(IdentityProviderConfig.tenant_id == root_id)
        result = await db.execute(query)
        return result.scalar_one_or_none()

    async def get_enabled(
        self, db: AsyncSession
    ) -> list[IdentityProviderConfig]:
        """Return only enabled provider configs."""
        result = await db.execute(
            select(IdentityProviderConfig).where(
                IdentityProviderConfig.is_enabled.is_(True)
            )
        )
        return list(result.scalars().all())

    # ── Create ────────────────────────────────────────────────────────────

    async def create_provider(
        self,
        db: AsyncSession,
        *,
        provider_scope: str,
        provider_type: str,
        display_name: str,
        issuer_url: str,
        client_id: str,
        client_secret: Optional[str] = None,
        public_client_id: Optional[str] = None,
        scopes: str = "openid profile email",
        claim_mappings: Optional[dict] = None,
        is_enabled: bool = True,
        default_tenant_role: Optional[str] = None,
        changed_by: str = "system",
        tenant_id: Optional[uuid.UUID] = None,
    ) -> IdentityProviderConfig:
        """Create a new identity provider config.

        Validates OIDC Discovery at the issuer URL before persisting.
        Rejects duplicate *provider_scope* entries — platform-wide when
        the tenancy switch is off, per ``(tenant_id, scope)`` slot when
        on.  With the switch on, *tenant_id* MUST be resolved — the
        retired NULL-tenant shared slot is never written.  With the
        switch off, *tenant_id* is ignored and the config is written to
        the ROOT tenant's slot (the root tenant IS the default tenant);
        when the root tenant is absent (empty DB pre-seed), the row is
        stored tenant-less.
        *default_tenant_role* — the JIT role preset key for first OIDC
        sign-ins (FIX-20260930-075014); validated against the seeded
        presets.
        """
        _validate_scope(provider_scope)
        _validate_provider_type(provider_type)
        _validate_default_tenant_role(default_tenant_role)
        if not (client_id or "").strip():
            # Discovery succeeds without a client — but authorize/token
            # calls would fail at the IdP with an opaque error.
            raise OIDCConfigError(
                "client_id is required: discovery alone does not prove the "
                "OIDC client exists in the realm."
            )
        if provider_scope == "user":
            # The frontend browser sign-in (authorize + PKCE token exchange
            # against the IdP) is driven by the PUBLIC client — required.
            if not (public_client_id or "").strip():
                raise OIDCConfigError(
                    "public_client_id (ui_client_id) is required for the "
                    "user scope: it is the PUBLIC client the frontend uses "
                    "for browser sign-in (PKCE, no secret)."
                )
        else:
            # Agent scope never uses ui_client_id — drop any value passed.
            public_client_id = None

        tenancy_on = await _multi_tenancy_on(db)

        if tenancy_on and tenant_id is None:
            # Shared slot retired: writes require a resolved tenant.
            raise OIDCConfigError(
                "A resolved tenant is required to create a provider config."
            )

        # Reject duplicates occupying the same slot
        if tenancy_on:
            existing = await self.get_by_scope(
                db, provider_scope, tenant_id=tenant_id
            )
        else:
            # Switch off: the ROOT tenant's slot is the only slot.
            root_id = await _root_tenant_id(db)
            tenant_id = root_id
            existing = await self.get_by_scope(db, provider_scope)
            if existing is None and root_id is None:
                # Empty DB pre-seed — no root tenant yet; address the
                # tenant-less slot so first-run seeding still works.
                existing = await db.execute(
                    select(IdentityProviderConfig).where(
                        IdentityProviderConfig.provider_scope == provider_scope,
                        IdentityProviderConfig.tenant_id.is_(None),
                    )
                )
                existing = existing.scalar_one_or_none()
        if existing is not None:
            raise OIDCConfigError(
                f"A provider config already exists for scope '{provider_scope}'."
            )

        issuer_url = issuer_url.rstrip("/")

        # Validate OIDC discovery before persisting
        await _validate_oidc_discovery(issuer_url)

        # Encrypt client secret
        config_id = uuid.uuid4()
        encrypted_secret: Optional[str] = None
        if client_secret:
            encrypted_secret = await get_vault().encrypt_scoped(
                client_secret,
                _client_secret_context(config_id, tenant_id),
                db,
            )

        config = IdentityProviderConfig(
            id=config_id,
            tenant_id=tenant_id,
            provider_scope=provider_scope,
            provider_type=provider_type,
            display_name=display_name,
            issuer_url=issuer_url,
            client_id=client_id,
            encrypted_client_secret=encrypted_secret,
            ui_client_id=public_client_id,
            scopes=scopes,
            claim_mappings=claim_mappings,
            is_enabled=is_enabled,
            default_tenant_role=default_tenant_role,
        )
        db.add(config)

        # Write audit entry
        _write_audit(
            db,
            config_id=config.id,
            changed_by=changed_by,
            change_type="created",
            changed_fields=list(
                _config_diff_fields(None, config)
            ),
            previous_values=None,
        )

        # Update setup state sentinel (root / tenancy-off scope only —
        # the sentinel tracks the platform's own (root) provider).
        if not tenancy_on:
            await _update_setup_state(db, provider_scope, configured=True)
        else:
            root_id = await _root_tenant_id(db)
            if root_id is not None and tenant_id == root_id:
                await _update_setup_state(db, provider_scope, configured=True)

        await db.flush()
        await db.refresh(config)
        logger.info(
            "OIDCConfigService: created provider scope=%s type=%s tenant=%s",
            provider_scope, provider_type, tenant_id,
        )
        return config

    # ── Update ────────────────────────────────────────────────────────────

    async def update_provider(
        self,
        db: AsyncSession,
        scope: str,
        *,
        provider_type: Optional[str] = None,
        display_name: Optional[str] = None,
        issuer_url: Optional[str] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        public_client_id: Optional[str] = None,
        scopes: Optional[str] = None,
        claim_mappings: Optional[dict] = None,
        is_enabled: Optional[bool] = None,
        default_tenant_role: Optional[str] = None,
        changed_by: str = "system",
        tenant_id: Optional[uuid.UUID] = None,
    ) -> IdentityProviderConfig:
        """Update an existing provider config by scope.

        Only non-``None`` fields are updated.  If *issuer_url* changes the
        new URL is validated via OIDC Discovery before persisting.  With
        multi-tenancy on, only the ``(tenant_id, scope)`` slot is
        addressed — other tenants' configs are invisible (fail-closed).
        """
        _validate_scope(scope)
        if provider_type is not None:
            _validate_provider_type(provider_type)
        if default_tenant_role is not None:
            _validate_default_tenant_role(default_tenant_role)
        if client_id is not None and not client_id.strip():
            raise OIDCConfigError(
                "client_id cannot be empty: discovery alone does not prove "
                "the OIDC client exists in the realm."
            )
        if scope == "user" and public_client_id is not None and not public_client_id.strip():
            # The PUBLIC client drives the frontend browser sign-in — it
            # cannot be cleared once configured.
            raise OIDCConfigError(
                "public_client_id (ui_client_id) cannot be empty for the "
                "user scope: it is the PUBLIC client the frontend uses for "
                "browser sign-in (PKCE, no secret)."
            )

        config = await self.get_by_scope(db, scope, tenant_id=tenant_id)
        if config is None:
            raise OIDCConfigError(
                f"No provider config exists for scope '{scope}'."
            )

        # Snapshot before change for audit
        previous_snapshot = _config_diff_fields(None, config)

        # Apply changes
        changed: list[str] = []
        if provider_type is not None and provider_type != config.provider_type:
            changed.append("provider_type")
            config.provider_type = provider_type
        if display_name is not None and display_name != config.display_name:
            changed.append("display_name")
            config.display_name = display_name
        if issuer_url is not None:
            issuer_url = issuer_url.rstrip("/")
            if issuer_url != config.issuer_url:
                changed.append("issuer_url")
                config.issuer_url = issuer_url
                await _validate_oidc_discovery(issuer_url)
        if client_id is not None and client_id != config.client_id:
            changed.append("client_id")
            config.client_id = client_id
        if client_secret is not None:
            changed.append("encrypted_client_secret")
            config.encrypted_client_secret = await get_vault().encrypt_scoped(
                client_secret,
                _client_secret_context(config.id, config.tenant_id),
                db,
            )
        if scope == "agent":
            # Agent scope never uses ui_client_id — ignore any value passed.
            pass
        elif public_client_id is not None:
            changed.append("ui_client_id")
            config.ui_client_id = public_client_id
        if scopes is not None and scopes != config.scopes:
            changed.append("scopes")
            config.scopes = scopes
        if claim_mappings is not None and claim_mappings != config.claim_mappings:
            changed.append("claim_mappings")
            config.claim_mappings = claim_mappings
        if is_enabled is not None and is_enabled != config.is_enabled:
            changed.append("is_enabled")
            config.is_enabled = is_enabled
        if default_tenant_role is not None and default_tenant_role != getattr(
            config, "default_tenant_role", None
        ):
            changed.append("default_tenant_role")
            config.default_tenant_role = default_tenant_role

        if changed:
            config.updated_at = datetime.now(timezone.utc)
            _write_audit(
                db,
                config_id=config.id,
                changed_by=changed_by,
                change_type="updated",
                changed_fields=changed,
                previous_values=previous_snapshot,
            )

        await db.flush()
        await db.refresh(config)
        logger.info(
            "OIDCConfigService: updated provider scope=%s fields=%s",
            scope, changed,
        )
        return config

    # ── Delete ────────────────────────────────────────────────────────────

    async def delete_provider(
        self,
        db: AsyncSession,
        scope: str,
        changed_by: str = "system",
        tenant_id: Optional[uuid.UUID] = None,
    ) -> None:
        """Delete a provider config by scope."""
        _validate_scope(scope)
        config = await self.get_by_scope(db, scope, tenant_id=tenant_id)
        if config is None:
            raise OIDCConfigError(
                f"No provider config exists for scope '{scope}'."
            )

        # Snapshot before deletion
        previous_snapshot = _config_diff_fields(None, config)

        # Write audit entry referencing the config before deletion
        _write_audit(
            db,
            config_id=config.id,
            changed_by=changed_by,
            change_type="deleted",
            changed_fields=list(_config_diff_fields(None, config)),
            previous_values=previous_snapshot,
        )

        await db.delete(config)

        # Update setup state sentinel
        await _update_setup_state(db, scope, configured=False)

        await db.flush()
        logger.info(
            "OIDCConfigService: deleted provider scope=%s", scope,
        )

    # ── Toggle ────────────────────────────────────────────────────────────

    async def toggle_provider(
        self,
        db: AsyncSession,
        scope: str,
        is_enabled: bool,
        changed_by: str = "system",
        tenant_id: Optional[uuid.UUID] = None,
    ) -> IdentityProviderConfig:
        """Enable or disable a provider without deleting its config."""
        _validate_scope(scope)
        config = await self.get_by_scope(db, scope, tenant_id=tenant_id)
        if config is None:
            raise OIDCConfigError(
                f"No provider config exists for scope '{scope}'."
            )

        previous_snapshot = _config_diff_fields(None, config)
        config.is_enabled = is_enabled
        config.updated_at = datetime.now(timezone.utc)

        _write_audit(
            db,
            config_id=config.id,
            changed_by=changed_by,
            change_type="updated",
            changed_fields=["is_enabled"],
            previous_values=previous_snapshot,
        )

        await db.flush()
        await db.refresh(config)
        logger.info(
            "OIDCConfigService: toggled provider scope=%s to is_enabled=%s",
            scope, is_enabled,
        )
        return config

    # ── Test connection ───────────────────────────────────────────────────

    async def test_connection(
        self,
        *,
        issuer_url: str,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
    ) -> dict:
        """Test OIDC connectivity for a given issuer.

        Returns per-step diagnostics without persisting anything.

        Returns
        -------
        dict
            With keys ``success`` (bool), ``steps`` (list of step dicts),
            ``discovery_doc`` (dict or None), and ``client_id_status``
            (dict with ``client_id`` / ``status`` / ``detail``, or None
            when discovery failed before the client probe ran).
        """
        issuer_url = issuer_url.rstrip("/")
        steps: list[dict] = []

        # Step 1: Fetch discovery document
        try:
            discovery = await _fetch_discovery(issuer_url)
            steps.append({
                "step": "discovery_fetch",
                "status": "passed",
                "detail": f"Successfully fetched from {issuer_url}/.well-known/openid-configuration",
            })
        except Exception as exc:
            steps.append({
                "step": "discovery_fetch",
                "status": "failed",
                "detail": str(exc),
            })
            return {
                "success": False,
                "steps": steps,
                "discovery_doc": None,
                "client_id_status": None,
            }

        # Step 2: Validate issuer match
        discovered_issuer = discovery.get("issuer", "")
        if discovered_issuer.rstrip("/") != issuer_url:
            steps.append({
                "step": "issuer_validation",
                "status": "failed",
                "detail": f"Issuer mismatch: expected={issuer_url}, got={discovered_issuer}",
            })
            return {
                "success": False,
                "steps": steps,
                "discovery_doc": discovery,
                "client_id_status": None,
            }
        steps.append({
            "step": "issuer_validation",
            "status": "passed",
            "detail": f"Issuer matches: {discovered_issuer}",
        })

        # Step 3: Validate the client (lightweight probe, no SDK)
        client_id_status = await _probe_client(discovery, client_id, steps)

        # Step 4: Verify JWKS endpoint
        jwks_uri = discovery.get("jwks_uri", "")
        if jwks_uri:
            try:
                async with httpx.AsyncClient(
                    timeout=10.0, verify=get_ssl_context()
                ) as http_client:
                    resp = await http_client.get(jwks_uri)
                    resp.raise_for_status()
                    jwks_data = resp.json()
                    keys = jwks_data.get("keys", [])
                    steps.append({
                        "step": "jwks_verification",
                        "status": "passed",
                        "detail": f"JWKS endpoint reachable, {len(keys)} key(s) found",
                    })
            except Exception as exc:
                steps.append({
                    "step": "jwks_verification",
                    "status": "failed",
                    "detail": f"JWKS endpoint unreachable: {exc}",
                })
        else:
            steps.append({
                "step": "jwks_verification",
                "status": "skipped",
                "detail": "No jwks_uri in discovery document",
            })

        # Step 5: Check token endpoint
        token_endpoint = discovery.get("token_endpoint", "")
        if token_endpoint:
            try:
                async with httpx.AsyncClient(
                    timeout=10.0, verify=get_ssl_context()
                ) as http_client:
                    resp = await http_client.get(token_endpoint)
                    # Token endpoint usually requires POST, so a 4xx is expected
                    steps.append({
                        "step": "token_endpoint_check",
                        "status": "passed",
                        "detail": f"Token endpoint reachable (HTTP {resp.status_code})",
                    })
            except Exception as exc:
                steps.append({
                    "step": "token_endpoint_check",
                    "status": "failed",
                    "detail": f"Token endpoint unreachable: {exc}",
                })
        else:
            steps.append({
                "step": "token_endpoint_check",
                "status": "skipped",
                "detail": "No token_endpoint in discovery document",
            })

        all_passed = all(s["status"] != "failed" for s in steps)
        return {
            "success": all_passed,
            "steps": steps,
            "discovery_doc": discovery,
            "client_id_status": client_id_status,
        }

    # ── Encryption helpers ────────────────────────────────────────────────

    @staticmethod
    def mask_secret(value: Optional[str]) -> Optional[str]:
        """Deprecated: return the configured indicator value only.

        Credential responses no longer echo any part of the stored ciphertext
        (the last characters of a ciphertext are still secret material). Call
        sites should use :func:`app.core.api_masking.configured_indicator`.
        Kept as a compatibility shim that never discloses ciphertext.
        """
        if not value:
            return None
        return "****"

    @staticmethod
    async def decrypt_secret(
        encrypted: Optional[str],
        *,
        record_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        db: AsyncSession,
    ) -> Optional[str]:
        """Decrypt a stored client secret for its owning provider record.

        Control Center only: the context is bound to
        ``(tenant/platform, identity_provider_configs, encrypted_client_secret,
        record id)``. Returns ``None`` for an empty value. The plaintext must
        never be returned to an API caller.
        """
        if not encrypted:
            return None
        return await get_vault().decrypt_scoped(
            encrypted,
            _client_secret_context(record_id, tenant_id),
            db,
        )


# ── Module-level helpers ───────────────────────────────────────────────────


def _validate_scope(scope: str) -> None:
    if scope not in _VALID_SCOPES:
        raise OIDCConfigError(
            f"Invalid provider_scope '{scope}'. Must be one of: {_VALID_SCOPES}"
        )


def _validate_provider_type(provider_type: str) -> None:
    if provider_type not in _VALID_PROVIDER_TYPES:
        raise OIDCConfigError(
            f"Invalid provider_type '{provider_type}'. "
            f"Must be one of: {_VALID_PROVIDER_TYPES}"
        )


def _validate_default_tenant_role(role_key: Optional[str]) -> None:
    """Reject unknown JIT default-role preset keys (FIX-20260930-075014)."""
    if role_key is None:
        return
    from app.services.tenancy.default_tenant_roles import DEFAULT_TENANT_ROLE_PRESETS

    if role_key not in DEFAULT_TENANT_ROLE_PRESETS:
        raise OIDCConfigError(
            f"Invalid default_tenant_role '{role_key}'. Must be one of: "
            f"{sorted(DEFAULT_TENANT_ROLE_PRESETS)}."
        )


async def _validate_oidc_discovery(issuer_url: str) -> dict:
    """Fetch OIDC Discovery and return it. Raises on any error."""
    return await _fetch_discovery(issuer_url)


# Definitive "this client does not exist" markers seen in IdP error
# responses (Keycloak renders "Client not found." in the HTML error
# page; others return invalid_client / unauthorized_client).  Only a
# match on one of these is treated as a definitive failure — anything
# else (login page HTML, redirects, 404s on unknown layouts) passes
# with a warning-level note, because IdPs respond very differently.
_INVALID_CLIENT_MARKERS = (
    "client not found",
    "unknown client",
    "invalid_client",
    "unauthorized_client",
    "client does not exist",
    "client_id not found",
    "unregistered client",
    "invalid oauth client",
)


async def _probe_client(
    discovery: dict,
    client_id: Optional[str],
    steps: list[dict],
) -> Optional[dict]:
    """Validate the client against the authorization endpoint.

    Appends a ``client_validation`` step and returns the
    ``client_id_status`` payload: ``{"client_id", "status", "detail"}``
    where status is ``missing`` | ``invalid`` | ``ok`` | ``warning``
    (or ``None`` if the step could not run).  A missing client_id is a
    WARNING, not a failure — discovery-only connectivity is still
    meaningful, but authorize/token calls will fail at the IdP.
    """
    if not (client_id or "").strip():
        step = {
            "step": "client_validation",
            "status": "warning",
            "detail": (
                "client_id is empty — discovery succeeded, but "
                "authorization/token calls will fail without a client."
            ),
        }
        steps.append(step)
        return {
            "client_id": None,
            "status": "missing",
            "detail": step["detail"],
        }

    auth_endpoint = discovery.get("authorization_endpoint", "")
    if not auth_endpoint:
        detail = (
            f"client_id='{client_id}' — no authorization_endpoint in "
            "discovery document; client existence not verified."
        )
        steps.append({
            "step": "client_validation",
            "status": "skipped",
            "detail": detail,
        })
        return {"client_id": client_id, "status": "warning", "detail": detail}

    import urllib.parse

    probe_url = (
        f"{auth_endpoint}?client_id={urllib.parse.quote(client_id, safe='')}"
        f"&response_type=code"
    )
    try:
        async with httpx.AsyncClient(
            timeout=10.0, verify=get_ssl_context(), follow_redirects=False
        ) as http_client:
            resp = await http_client.get(probe_url)
    except Exception as exc:
        detail = (
            f"client_id='{client_id}' — authorization endpoint probe "
            f"failed ({exc}); client existence not verified."
        )
        steps.append({
            "step": "client_validation",
            "status": "warning",
            "detail": detail,
        })
        return {"client_id": client_id, "status": "warning", "detail": detail}

    body = (resp.text or "")[:8192].lower()
    if resp.status_code in (400, 401) and any(
        marker in body for marker in _INVALID_CLIENT_MARKERS
    ):
        detail = (
            f"client_id='{client_id}' was rejected by the identity "
            f"provider (HTTP {resp.status_code}) — the client does not "
            "exist in this realm."
        )
        steps.append({
            "step": "client_validation",
            "status": "failed",
            "detail": detail,
        })
        return {"client_id": client_id, "status": "invalid", "detail": detail}

    # Not definitive: IdPs show their login page, redirect, or an
    # opaque error page even for valid clients. Pass with a note.
    detail = (
        f"client_id='{client_id}' accepted (no definitive invalid-client "
        "error from the authorization endpoint)."
    )
    steps.append({
        "step": "client_validation",
        "status": "passed",
        "detail": detail,
    })
    return {"client_id": client_id, "status": "ok", "detail": detail}


async def _fetch_discovery(issuer_url: str) -> dict:
    """Fetch .well-known/openid-configuration from *issuer_url*."""
    discovery_url = f"{issuer_url}/.well-known/openid-configuration"
    try:
        async with httpx.AsyncClient(
            timeout=15.0, verify=get_ssl_context()
        ) as http_client:
            resp = await http_client.get(discovery_url)
            resp.raise_for_status()
            return resp.json()
    except httpx.ConnectError as exc:
        raise OIDCConfigError(
            f"Cannot reach issuer at {issuer_url}: connection refused"
        ) from exc
    except httpx.TimeoutException as exc:
        raise OIDCConfigError(
            f"Timeout connecting to issuer at {issuer_url}"
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise OIDCConfigError(
            f"Discovery endpoint returned HTTP {exc.response.status_code} "
            f"for {issuer_url}"
        ) from exc
    except Exception as exc:
        raise OIDCConfigError(
            f"Failed to fetch discovery document from {issuer_url}: {exc}"
        ) from exc


def _config_diff_fields(
    _old: Optional[IdentityProviderConfig],
    new: IdentityProviderConfig,
) -> dict:
    """Build a snapshot of the config fields (no secret material).

    The client secret is represented only as a configured indicator — never
    a masked ciphertext fragment, which is still credential material.
    """
    return {
        "provider_scope": new.provider_scope,
        "provider_type": new.provider_type,
        "display_name": new.display_name,
        "issuer_url": new.issuer_url,
        "client_id": new.client_id,
        "client_secret_configured": bool(new.encrypted_client_secret),
        "scopes": new.scopes,
        "claim_mappings": new.claim_mappings,
        "is_enabled": new.is_enabled,
        "default_tenant_role": getattr(new, "default_tenant_role", None),
    }


def _write_audit(
    db: AsyncSession,
    *,
    config_id: uuid.UUID,
    changed_by: str,
    change_type: str,
    changed_fields: list[str],
    previous_values: Optional[dict] = None,
) -> None:
    """Write an immutable audit entry (not flushed — caller flushes)."""
    audit = IdentityProviderConfigAudit(
        id=uuid.uuid4(),
        config_id=config_id,
        changed_by=changed_by,
        change_type=change_type,
        changed_fields=changed_fields,
        previous_values=previous_values,
    )
    db.add(audit)


async def _update_setup_state(
    db: AsyncSession, scope: str, *, configured: bool
) -> None:
    """Update the single-row ``IdentityProviderSetupState`` sentinel."""
    result = await db.execute(select(IdentityProviderSetupState))
    state = result.scalar_one_or_none()
    if state is None:
        state = IdentityProviderSetupState(id=uuid.uuid4())
        db.add(state)

    if scope == "user":
        state.user_provider_configured = configured
    elif scope == "agent":
        state.agent_provider_configured = configured
    await db.flush()
