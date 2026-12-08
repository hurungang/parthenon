"""Startup validation for tenant secret protection (Phase 7).

Control Center is the only service that holds key material, so a missing,
placeholder, or weak external master key must be caught *before* the service
serves traffic. The rule is asymmetric by design:

* ``ENVIRONMENT=production`` — startup is **refused** with a typed error whose
  message names the configuration variable and explains the required action.
  The key value itself is never included (a key in a startup error would end up
  in logs and crash reporters).
* any other environment (``development`` / ``test``) — an explicit warning is
  logged and startup continues, so local development is possible while the
  risk stays visible.

The validator is deliberately side-effect free apart from logging and raising:
it never calls ``sys.exit`` and never touches the database, so tests can assert
both paths in-process.
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.config import (
    CredentialVaultKeyStrength,
    classify_credential_vault_key,
)

logger = logging.getLogger(__name__)

#: The configuration variable the operator must fix.
CREDENTIAL_VAULT_KEY_VARIABLE = "CREDENTIAL_VAULT_KEY"

#: Log event names (see operations.md, §2 Logging).
EVENT_REFUSED = "secret.key.validation_refused"
EVENT_WARNING = "secret.key.validation_warning"

#: Strengths that are never acceptable in production.
UNSAFE_STRENGTHS: frozenset[CredentialVaultKeyStrength] = frozenset(
    {
        CredentialVaultKeyStrength.missing,
        CredentialVaultKeyStrength.placeholder,
        CredentialVaultKeyStrength.weak,
    }
)

#: Warnings already emitted when ``warn_once`` is used (avoids one warning per
#: ``create_app()`` call in the test suite).
_EMITTED_WARNINGS: set[tuple[str, str]] = set()


class SecretProtectionConfigError(RuntimeError):
    """Production startup refused because secret protection is unsafe.

    Carries the offending variable and its classification for structured
    handling. The message is actionable and never contains the key value.
    """

    def __init__(
        self,
        message: str,
        *,
        variable: str = CREDENTIAL_VAULT_KEY_VARIABLE,
        strength: CredentialVaultKeyStrength,
        environment: str,
    ) -> None:
        super().__init__(message)
        self.variable = variable
        self.strength = strength
        self.environment = environment


def _action_for(strength: CredentialVaultKeyStrength) -> str:
    if strength is CredentialVaultKeyStrength.missing:
        return (
            "Provision a unique, high-entropy master key of at least 32 bytes "
            f"(for example `openssl rand -base64 48`) in {CREDENTIAL_VAULT_KEY_VARIABLE} "
            "on every Control Center replica, then restart."
        )
    if strength is CredentialVaultKeyStrength.placeholder:
        return (
            "Replace the placeholder value with a unique, high-entropy master "
            f"key of at least 32 bytes (for example `openssl rand -base64 48`) "
            f"in {CREDENTIAL_VAULT_KEY_VARIABLE} on every Control Center replica, "
            "then restart."
        )
    return (
        "Use at least 32 bytes of high-entropy material (not a repeated or "
        f"trivial pattern) in {CREDENTIAL_VAULT_KEY_VARIABLE} on every Control "
        "Center replica, then restart."
    )


def _refusal_message(
    strength: CredentialVaultKeyStrength, environment: str
) -> str:
    reason = {
        CredentialVaultKeyStrength.missing: "is not configured",
        CredentialVaultKeyStrength.placeholder: "still holds a known placeholder value",
        CredentialVaultKeyStrength.weak: "is below the required strength",
    }[strength]
    return (
        f"{CREDENTIAL_VAULT_KEY_VARIABLE} {reason}. Production startup "
        f"(ENVIRONMENT={environment}) is refused because Control Center cannot "
        f"protect tenant secrets with an unsafe master key. {_action_for(strength)} "
        "See docs/changes/encrypt-tenant-secrets/operations.md (Key Lifecycle)."
    )


def _warning_message(
    strength: CredentialVaultKeyStrength, environment: str
) -> str:
    reason = {
        CredentialVaultKeyStrength.missing: "is not configured",
        CredentialVaultKeyStrength.placeholder: "still holds a known placeholder value",
        CredentialVaultKeyStrength.weak: "is below the required strength",
    }[strength]
    return (
        f"{CREDENTIAL_VAULT_KEY_VARIABLE} {reason}. Non-production environment "
        f"(ENVIRONMENT={environment}) continues, but secrets protected with this "
        f"key are not safe. {_action_for(strength)}"
    )


def _resolve_environment(settings: Any) -> str:
    environment = getattr(settings, "environment", "development")
    return str(environment or "development").lower()


def _check_key_loads(settings: Any) -> None:
    """Structurally validate that the configured key can build a key manager.

    Guards against a well-classified value that is still unusable (for example
    a malformed key identifier or a previous-key slot equal to the active one).
    Raises the underlying typed error; callers decide whether that refuses
    startup.
    """
    from app.core.key_management import ProtectionKeyManager

    ProtectionKeyManager.from_settings(settings)


def validate_secret_protection_config(
    settings: Any,
    *,
    warn_once: bool = False,
) -> CredentialVaultKeyStrength:
    """Validate the configured external master key for secret protection.

    Returns the classification (:class:`CredentialVaultKeyStrength`). Raises
    :class:`SecretProtectionConfigError` when ``ENVIRONMENT=production`` and the
    key is missing, a known placeholder, weak, or structurally unusable.
    Non-production logs an explicit warning for the same classifications and
    returns normally.

    ``settings`` may be any object exposing ``environment`` and
    ``credential_vault_key`` (plus the optional key-id/previous-key fields);
    tests use lightweight stand-ins.
    """
    strength = classify_credential_vault_key(
        getattr(settings, "credential_vault_key", None)
    )
    environment = _resolve_environment(settings)
    is_production = environment == "production"

    if strength is not CredentialVaultKeyStrength.safe:
        message = (
            _refusal_message(strength, environment)
            if is_production
            else _warning_message(strength, environment)
        )
        if is_production:
            # Log a value-free event, then refuse. Never echo the key.
            logger.error(
                "%s variable=%s strength=%s environment=%s",
                EVENT_REFUSED,
                CREDENTIAL_VAULT_KEY_VARIABLE,
                strength.value,
                environment,
            )
            raise SecretProtectionConfigError(
                message,
                variable=CREDENTIAL_VAULT_KEY_VARIABLE,
                strength=strength,
                environment=environment,
            )
        _emit_warning_once_or_always(
            (environment, strength.value), message, warn_once=warn_once
        )
        return strength

    # The classification is safe; make sure the key is actually loadable.
    try:
        _check_key_loads(settings)
    except Exception as exc:  # noqa: BLE001 — classified below
        reason = (
            f"{CREDENTIAL_VAULT_KEY_VARIABLE} is configured but could not be "
            f"loaded as a usable master key ({type(exc).__name__})."
        )
        if is_production:
            logger.error(
                "%s variable=%s strength=%s environment=%s error=%s",
                EVENT_REFUSED,
                CREDENTIAL_VAULT_KEY_VARIABLE,
                strength.value,
                environment,
                type(exc).__name__,
            )
            raise SecretProtectionConfigError(
                f"{reason} Production startup (ENVIRONMENT={environment}) is "
                "refused because Control Center cannot load its master key. "
                f"{_action_for(CredentialVaultKeyStrength.weak)}",
                variable=CREDENTIAL_VAULT_KEY_VARIABLE,
                strength=strength,
                environment=environment,
            ) from exc
        _emit_warning_once_or_always(
            (environment, "unloadable"),
            f"{reason} Non-production environment (ENVIRONMENT={environment}) "
            "continues, but secret protection will fail at runtime.",
            warn_once=warn_once,
        )
        return strength

    return strength


def _emit_warning_once_or_always(
    key: tuple[str, str], message: str, *, warn_once: bool
) -> None:
    if warn_once:
        if key in _EMITTED_WARNINGS:
            return
        _EMITTED_WARNINGS.add(key)
    logger.warning(
        "%s variable=%s %s",
        EVENT_WARNING,
        CREDENTIAL_VAULT_KEY_VARIABLE,
        message,
    )
