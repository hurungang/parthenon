"""Provider selection and property adaptation for platform email.

This is a thin seam: the existing SMTP / SendGrid / Resend provider classes are
reused **unchanged** through
:class:`~app.services.notifications.providers.base.BaseChannelProvider`.  No
platform-specific provider implementation is added.

* :func:`select_platform_email_provider` maps the integration's provider family
  to the existing provider class.
* :func:`build_provider_properties` adapts the decrypted integration values to
  the exact property names the providers read, injecting the integration's
  sender identity so one sender is authoritative.
"""
from __future__ import annotations

from collections.abc import Mapping

from app.db.models.platform_email_integration import PlatformEmailProviderFamily
from app.services.notifications.providers.base import BaseChannelProvider
from app.services.notifications.providers.resend import ResendChannelProvider
from app.services.notifications.providers.sendgrid import SendGridChannelProvider
from app.services.notifications.providers.smtp import SMTPChannelProvider


class UnsupportedPlatformEmailProviderError(Exception):
    """The integration names a provider family the platform cannot dispatch."""

    def __init__(self, provider_family: object) -> None:
        self.provider_family = provider_family
        super().__init__(
            f"Unsupported platform email provider family: {provider_family!r}"
        )


def _coerce_family(
    provider_family: PlatformEmailProviderFamily | str,
) -> PlatformEmailProviderFamily:
    if isinstance(provider_family, PlatformEmailProviderFamily):
        return provider_family
    try:
        return PlatformEmailProviderFamily(str(provider_family).strip().lower())
    except ValueError as exc:  # unknown family — fail before any network call
        raise UnsupportedPlatformEmailProviderError(provider_family) from exc


def select_platform_email_provider(
    provider_family: PlatformEmailProviderFamily | str,
) -> BaseChannelProvider:
    """Return the existing provider instance for the family."""
    family = _coerce_family(provider_family)
    if family is PlatformEmailProviderFamily.smtp:
        return SMTPChannelProvider()
    if family is PlatformEmailProviderFamily.sendgrid:
        return SendGridChannelProvider()
    if family is PlatformEmailProviderFamily.resend:
        return ResendChannelProvider()
    raise UnsupportedPlatformEmailProviderError(provider_family)


def build_provider_properties(
    provider_family: PlatformEmailProviderFamily | str,
    values: Mapping[str, str],
    *,
    sender_address: str,
    sender_name: str | None = None,
) -> dict[str, str]:
    """Adapt decrypted integration values to the provider's property contract.

    ``values`` holds the stored non-secret settings plus the decrypted
    credential (e.g. ``smtp_password`` / ``api_key``).  The integration's sender
    identity is injected as ``from_address`` (and ``from_name`` where the
    provider supports it) so it is authoritative.
    """
    family = _coerce_family(provider_family)
    properties: dict[str, str] = {
        str(key): str(value)
        for key, value in values.items()
        if value is not None
    }
    properties["from_address"] = sender_address
    properties.pop("sender_address", None)
    properties.pop("sender_name", None)

    if family is PlatformEmailProviderFamily.smtp:
        # The SMTP provider defaults to TLS unless explicitly switched off.
        properties.setdefault("use_tls", "true")
        properties.pop("from_name", None)
    elif family is PlatformEmailProviderFamily.sendgrid:
        if sender_name:
            properties["from_name"] = sender_name
        else:
            properties.pop("from_name", None)
    elif family is PlatformEmailProviderFamily.resend:
        # Resend has no sender-name field in the existing provider contract.
        properties.pop("from_name", None)

    return properties
