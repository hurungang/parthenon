"""Service for the singleton platform email integration.

Responsibilities:

* per-provider required settings and field-level validation
  (:data:`PROVIDER_SPECS`);
* save / update / disable with property reconciliation and credential
  preservation;
* removal and the integration lifecycle audit events;
* the read-side view with **configured indicators only** (never a secret value,
  fragment or length);
* the delivery record query.

The service never commits — the API route owns the transaction.  Every value in
the property table is envelope-encrypted under the platform scope; only the
dispatcher ever decrypts a credential, and only at send time.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.api_masking import configured_indicator
from app.core.log_redaction import redact_text
from app.db.models.platform_email_delivery import (
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_email_integration import (
    PlatformEmailIntegrationProperty,
    PlatformEmailProviderFamily,
)
from app.db.models.tenant_audit_event import (
    TenantAuditActorType,
    TenantAuditEventType,
)
from app.services.email.platform_email_availability import (
    PlatformEmailAvailability,
    PlatformEmailAvailabilityView,
    resolve_platform_email_availability,
)
from app.services.email.platform_email_repository import (
    PlatformEmailIntegrationRepository,
)
from app.services.email.platform_email_secrets import (
    decrypt_integration_property,
    encrypt_integration_property,
)
from app.services.tenancy.platform_account_auth_service import (
    is_valid_email,
    normalize_email,
)
from app.services.tenancy.root_tenant import get_root_tenant_id
from app.services.tenancy.tenant_audit_service import TenantAuditService

if TYPE_CHECKING:  # pragma: no cover - typing-only, avoids an import cycle
    from app.services.email.platform_mail_dispatcher import PlatformMailOutcome

logger = logging.getLogger(__name__)

#: Delivery record list caps (support query).
DELIVERY_LIST_DEFAULT_LIMIT = 50
DELIVERY_LIST_MAX_LIMIT = 200

#: SMTP port bounds.
_SMTP_PORT_MIN = 1
_SMTP_PORT_MAX = 65535


@dataclass(frozen=True)
class ProviderSpec:
    """Required/optional keys for one provider family."""

    #: Key name of the single credential property.
    secret_key: str
    #: Non-secret keys that must be present and non-empty.
    required_non_secret: tuple[str, ...] = ()
    #: Further non-secret keys accepted when supplied.
    optional_non_secret: frozenset[str] = frozenset()

    @property
    def allowed_non_secret(self) -> frozenset[str]:
        return frozenset(self.required_non_secret) | self.optional_non_secret


#: Per-family required settings and the secret key name.
PROVIDER_SPECS: dict[PlatformEmailProviderFamily, ProviderSpec] = {
    PlatformEmailProviderFamily.smtp: ProviderSpec(
        secret_key="smtp_password",
        required_non_secret=("smtp_host", "smtp_port", "smtp_username"),
        optional_non_secret=frozenset({"use_tls"}),
    ),
    PlatformEmailProviderFamily.sendgrid: ProviderSpec(secret_key="api_key"),
    PlatformEmailProviderFamily.resend: ProviderSpec(secret_key="api_key"),
}


class PlatformEmailConfigError(Exception):
    """Typed, field-level validation rejection for the settings API.

    ``field_errors`` maps a form field name to a message suitable for inline
    display.  Messages never echo a credential value, fragment or length.
    """

    def __init__(self, field_errors: Mapping[str, str]) -> None:
        self.field_errors: dict[str, str] = dict(field_errors)
        summary = "; ".join(
            f"{key}: {message}" for key, message in self.field_errors.items()
        )
        super().__init__(summary or "The platform email configuration is invalid.")


@dataclass(frozen=True)
class PlatformEmailIntegrationView:
    """Read-side projection of the integration (configured indicators only)."""

    configured: bool
    enabled: bool
    provider_family: str | None
    sender_address: str | None
    sender_name: str | None
    settings: dict[str, str] = field(default_factory=dict)
    secret_configured: dict[str, bool] = field(default_factory=dict)
    availability: PlatformEmailAvailabilityView = field(
        default_factory=lambda: PlatformEmailAvailabilityView(
            PlatformEmailAvailability.not_configured
        )
    )
    last_tested_at: datetime | None = None


@dataclass(frozen=True)
class _ValidatedConfig:
    provider_family: PlatformEmailProviderFamily
    sender_address: str
    sender_name: str | None
    settings: dict[str, str]
    credential: str | None


class PlatformEmailIntegrationService:
    """Validation, persistence, view assembly and audit for the integration."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db
        self._repo = PlatformEmailIntegrationRepository(db)

    # ── Validation ───────────────────────────────────────────────────────────

    def _validate_config(
        self,
        *,
        provider_family: PlatformEmailProviderFamily | str | None,
        sender_address: str | None,
        sender_name: str | None,
        settings: Mapping[str, str] | None,
        credential: str | None,
        stored_secret_keys: set[str],
    ) -> _ValidatedConfig:
        errors: dict[str, str] = {}
        supplied_settings: dict[str, str] = {
            str(key): "" if value is None else str(value)
            for key, value in (settings or {}).items()
        }

        family: PlatformEmailProviderFamily | None = None
        if provider_family is None or (
            isinstance(provider_family, str) and not provider_family.strip()
        ):
            errors["provider_family"] = "A provider family is required."
        elif isinstance(provider_family, PlatformEmailProviderFamily):
            family = provider_family
        else:
            try:
                family = PlatformEmailProviderFamily(
                    str(provider_family).strip().lower()
                )
            except ValueError:
                errors["provider_family"] = (
                    "Choose one of: smtp, sendgrid, resend."
                )

        address = normalize_email(sender_address or "")
        if not address:
            errors["sender_address"] = "A sender address is required."
        elif not is_valid_email(address):
            errors["sender_address"] = "Enter a valid sender email address."
        elif len(address) > 320:
            errors["sender_address"] = "The sender address is too long."

        name = (sender_name or "").strip() or None
        if name is not None and len(name) > 200:
            errors["sender_name"] = "The sender name must be at most 200 characters."

        clean_settings: dict[str, str] = {}
        if family is not None:
            spec = PROVIDER_SPECS[family]
            for key, value in supplied_settings.items():
                if key not in spec.allowed_non_secret:
                    errors[key] = "Unknown or unsupported setting for this provider."
                    continue
                if key == "smtp_port":
                    continue  # validated below
                if key == "use_tls":
                    continue
                stripped = value.strip()
                if stripped:
                    clean_settings[key] = stripped

            for key in spec.required_non_secret:
                if not supplied_settings.get(key, "").strip():
                    errors.setdefault(
                        key,
                        f"{key} is required for the {family.value} provider.",
                    )

            if "smtp_port" in supplied_settings and supplied_settings[
                "smtp_port"
            ].strip():
                raw_port = supplied_settings["smtp_port"].strip()
                try:
                    port = int(raw_port)
                except (TypeError, ValueError):
                    errors["smtp_port"] = "The SMTP port must be a whole number."
                else:
                    if not (_SMTP_PORT_MIN <= port <= _SMTP_PORT_MAX):
                        errors["smtp_port"] = (
                            f"The SMTP port must be between {_SMTP_PORT_MIN} "
                            f"and {_SMTP_PORT_MAX}."
                        )
                    else:
                        clean_settings["smtp_port"] = str(port)

            if "use_tls" in supplied_settings and supplied_settings[
                "use_tls"
            ].strip():
                tls_raw = supplied_settings["use_tls"].strip().lower()
                if tls_raw not in {"true", "false"}:
                    errors["use_tls"] = "The TLS flag must be true or false."
                else:
                    clean_settings["use_tls"] = tls_raw

        # A blank credential means "keep the stored one"; on a first
        # configuration (or after a provider-family change, where the stored
        # secret key no longer matches) a credential is mandatory.
        credential_value = credential if credential else None
        if credential_value is None:
            if family is None or PROVIDER_SPECS[family].secret_key not in stored_secret_keys:
                errors["credential"] = (
                    "A credential is required for this provider."
                )

        if errors:
            raise PlatformEmailConfigError(errors)

        assert family is not None  # narrows for the type checker
        return _ValidatedConfig(
            provider_family=family,
            sender_address=address,
            sender_name=name,
            settings=clean_settings,
            credential=credential_value,
        )

    # ── Read view ────────────────────────────────────────────────────────────

    async def get_view(self) -> PlatformEmailIntegrationView:
        """Assemble the integration view with configured indicators only."""
        integration = await self._repo.get_integration()
        availability = await resolve_platform_email_availability(
            self._db, integration
        )
        if integration is None:
            return PlatformEmailIntegrationView(
                configured=False,
                enabled=False,
                provider_family=None,
                sender_address=None,
                sender_name=None,
                availability=availability,
            )

        settings: dict[str, str] = {}
        secret_configured: dict[str, bool] = {}
        for prop in integration.properties:
            if prop.is_secret:
                secret_configured[prop.key] = configured_indicator(
                    prop.encrypted_value
                )
                continue
            try:
                settings[prop.key] = await decrypt_integration_property(
                    prop.encrypted_value, prop.id, self._db
                )
            except Exception:
                logger.warning(
                    "Failed to decrypt platform email property "
                    "integration_id=%s key=%s",
                    integration.id,
                    prop.key,
                )

        spec = PROVIDER_SPECS.get(integration.provider_family)
        if spec is not None:
            secret_configured.setdefault(spec.secret_key, False)

        return PlatformEmailIntegrationView(
            configured=True,
            enabled=integration.enabled,
            provider_family=integration.provider_family.value
            if integration.provider_family
            else None,
            sender_address=integration.sender_address,
            sender_name=integration.sender_name,
            settings=settings,
            secret_configured=secret_configured,
            availability=availability,
            last_tested_at=integration.last_tested_at,
        )

    # ── Save / disable ───────────────────────────────────────────────────────

    async def save_integration(
        self,
        *,
        enabled: bool,
        provider_family: PlatformEmailProviderFamily | str | None = None,
        sender_address: str | None = None,
        sender_name: str | None = None,
        settings: Mapping[str, str] | None = None,
        credential: str | None = None,
        actor_id: uuid.UUID | None = None,
        actor_ip: str | None = None,
    ) -> PlatformEmailIntegrationView:
        """Create, update or disable the singleton integration.

        Creating while a row exists is an update.  The stored credential is
        preserved when ``credential`` is omitted; a supplied credential
        replaces it and is never echoed back.  Health facts reset when the
        provider family or sender changes, or when the credential is replaced,
        so a configuration change can never inherit ``working``.
        """
        existing = await self._repo.get_integration()
        previous_enabled = existing.enabled if existing is not None else None
        availability_before = (
            await resolve_platform_email_availability(self._db, existing)
        ).status

        supplied_settings = {
            str(key): "" if value is None else str(value)
            for key, value in (settings or {}).items()
        }
        no_config_supplied = (
            provider_family is None
            and not (sender_address or "").strip()
            and not (sender_name or "").strip()
            and not supplied_settings
            and credential is None
        )

        if no_config_supplied:
            if existing is None:
                raise PlatformEmailConfigError(
                    {"provider_family": "A provider family is required."}
                )
            if enabled == existing.enabled:
                return await self.get_view()
            await self._repo.set_enabled(
                existing, enabled, updated_by_id=actor_id
            )
            view = await self.get_view()
            await self._audit(
                (
                    TenantAuditEventType.platform_email_integration_disabled
                    if not enabled
                    else TenantAuditEventType.platform_email_integration_updated
                ),
                actor_id=actor_id,
                actor_ip=actor_ip,
                detail={
                    "provider_family": existing.provider_family.value,
                    "sender_address": existing.sender_address,
                    "enabled": enabled,
                    "availability_before": availability_before.value,
                    "availability_after": view.availability.status.value,
                },
            )
            return view

        existing_properties: dict[str, PlatformEmailIntegrationProperty] = (
            {prop.key: prop for prop in existing.properties}
            if existing is not None
            else {}
        )
        stored_secret_keys = {
            prop.key for prop in existing_properties.values() if prop.is_secret
        }

        validated = self._validate_config(
            provider_family=provider_family,
            sender_address=sender_address,
            sender_name=sender_name,
            settings=supplied_settings,
            credential=credential,
            stored_secret_keys=stored_secret_keys,
        )
        spec = PROVIDER_SPECS[validated.provider_family]

        reset_health = (
            existing is None
            or existing.provider_family != validated.provider_family
            or normalize_email(existing.sender_address)
            != validated.sender_address
            or validated.credential is not None
        )

        # Encrypt every supplied value AAD-bound to its (possibly pre-assigned)
        # row id.  Only the service layer encrypts; the repository never does.
        record_ids: dict[str, uuid.UUID] = {}
        encrypted_values: dict[str, str] = {}
        for key, value in validated.settings.items():
            row_id = (
                existing_properties[key].id
                if key in existing_properties
                else uuid.uuid4()
            )
            record_ids[key] = row_id
            encrypted_values[key] = await encrypt_integration_property(
                value, row_id, self._db
            )
        incoming_keys = set(validated.settings)

        if validated.credential is not None:
            row_id = (
                existing_properties[spec.secret_key].id
                if spec.secret_key in existing_properties
                else uuid.uuid4()
            )
            record_ids[spec.secret_key] = row_id
            encrypted_values[spec.secret_key] = await encrypt_integration_property(
                validated.credential, row_id, self._db
            )
            incoming_keys.add(spec.secret_key)

        integration = await self._repo.upsert_integration(
            provider_family=validated.provider_family,
            sender_address=validated.sender_address,
            sender_name=validated.sender_name,
            enabled=enabled,
            updated_by_id=actor_id,
            reset_health=reset_health,
        )
        await self._repo.replace_properties(
            integration,
            encrypted_values=encrypted_values,
            incoming_keys=incoming_keys,
            secret_keys={spec.secret_key},
            record_ids=record_ids,
        )

        view = await self.get_view()

        before_keys = set(existing_properties)
        preserved_secret = (
            set()
            if validated.credential is not None
            else ({spec.secret_key} & before_keys)
        )
        after_keys = incoming_keys | preserved_secret

        if existing is None:
            event_type = TenantAuditEventType.platform_email_integration_created
        elif not enabled and previous_enabled:
            event_type = TenantAuditEventType.platform_email_integration_disabled
        else:
            event_type = TenantAuditEventType.platform_email_integration_updated

        detail: dict[str, object] = {
            "provider_family": validated.provider_family.value,
            "sender_address": validated.sender_address,
            "keys_supplied": sorted(incoming_keys),
            "keys_removed": sorted(before_keys - after_keys),
            "credential_replaced": validated.credential is not None,
            "availability_before": availability_before.value,
            "availability_after": view.availability.status.value,
        }
        if event_type is TenantAuditEventType.platform_email_integration_disabled:
            detail["enabled"] = False

        await self._audit(
            event_type,
            actor_id=actor_id,
            actor_ip=actor_ip,
            detail=detail,
        )
        return view

    # ── Removal ──────────────────────────────────────────────────────────────

    async def remove_integration(
        self,
        *,
        actor_id: uuid.UUID | None = None,
        actor_ip: str | None = None,
    ) -> PlatformEmailIntegrationView:
        """Remove the integration, destroying its properties (the credential).

        Historical delivery records survive with a null integration reference.
        """
        existing = await self._repo.get_integration()
        if existing is None:
            return await self.get_view()

        availability_before = (
            await resolve_platform_email_availability(self._db, existing)
        ).status
        await self._audit(
            TenantAuditEventType.platform_email_integration_removed,
            actor_id=actor_id,
            actor_ip=actor_ip,
            detail={
                "provider_family": existing.provider_family.value,
                "sender_address": existing.sender_address,
                "availability_before": availability_before.value,
            },
        )
        await self._repo.delete_integration(existing)
        return await self.get_view()

    # ── Test-send audit ──────────────────────────────────────────────────────

    async def record_tested(
        self,
        *,
        actor_id: uuid.UUID | None,
        actor_ip: str | None,
        recipient_address: str,
        outcome: "PlatformMailOutcome",
    ) -> None:
        """Audit an operator test send (actor, recipient, true outcome).

        Written fire-and-forget-safe so an audit failure can never undo or mask
        the delivery evidence.  Never carries a credential.
        """
        await TenantAuditService().record_safe(
            self._db,
            TenantAuditEventType.platform_email_integration_tested,
            tenant_id=await get_root_tenant_id(self._db),
            actor_type=TenantAuditActorType.platform_admin,
            actor_id=actor_id,
            actor_ip=actor_ip,
            target_resource="platform_email_integration",
            detail={
                "recipient_address": recipient_address,
                "outcome": outcome.status.value,
                "provider_reason": (
                    redact_text(outcome.error) if outcome.error else None
                ),
            },
            is_security_relevant=True,
        )

    # ── Delivery record ──────────────────────────────────────────────────────

    async def list_deliveries(
        self,
        *,
        consumer: PlatformEmailConsumer | None = None,
        status: PlatformEmailDeliveryStatus | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = DELIVERY_LIST_DEFAULT_LIMIT,
        offset: int = 0,
    ) -> list[PlatformEmailDelivery]:
        """Newest-first delivery record with filters and a hard paging cap."""
        capped_limit = min(
            max(int(limit), 1), DELIVERY_LIST_MAX_LIMIT
        )
        capped_offset = max(int(offset), 0)

        stmt = (
            select(PlatformEmailDelivery)
            .order_by(
                PlatformEmailDelivery.created_at.desc(),
                PlatformEmailDelivery.id.desc(),
            )
            .limit(capped_limit)
            .offset(capped_offset)
            .execution_options(populate_existing=True)
        )
        if consumer is not None:
            stmt = stmt.where(PlatformEmailDelivery.consumer == consumer)
        if status is not None:
            stmt = stmt.where(PlatformEmailDelivery.status == status)
        if date_from is not None:
            stmt = stmt.where(PlatformEmailDelivery.created_at >= date_from)
        if date_to is not None:
            stmt = stmt.where(PlatformEmailDelivery.created_at <= date_to)

        result = await self._db.execute(stmt)
        return list(result.scalars().all())

    # ── Internal ─────────────────────────────────────────────────────────────

    async def _audit(
        self,
        event_type: TenantAuditEventType,
        *,
        actor_id: uuid.UUID | None,
        actor_ip: str | None,
        detail: Mapping[str, object],
    ) -> None:
        await TenantAuditService().record(
            self._db,
            event_type,
            tenant_id=await get_root_tenant_id(self._db),
            actor_type=TenantAuditActorType.platform_admin,
            actor_id=actor_id,
            actor_ip=actor_ip,
            target_resource="platform_email_integration",
            detail=dict(detail),
            is_security_relevant=True,
        )
