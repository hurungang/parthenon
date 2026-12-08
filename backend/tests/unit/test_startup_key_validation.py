"""Tests for startup validation of the secret-protection master key (Phase 7).

Production must refuse a missing, placeholder, or weak key with an actionable
message naming ``CREDENTIAL_VAULT_KEY`` and never echoing the value.
Non-production must warn explicitly and continue. Everything runs in-process:
the validator raises a typed error and never calls ``sys.exit``.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from app.core.config import CredentialVaultKeyStrength
from app.core.startup_validation import (
    CREDENTIAL_VAULT_KEY_VARIABLE,
    EVENT_REFUSED,
    EVENT_WARNING,
    SecretProtectionConfigError,
    validate_secret_protection_config,
)

#: The value shipped in config defaults — must be treated as a placeholder.
SHIPPED_PLACEHOLDER = "change-me-32-byte-key-for-aes256!"
#: A structurally weak key (shorter than 32 bytes).
WEAK_KEY = "short-key"
#: A valid, high-entropy key (>= 32 bytes, varied characters).
SAFE_KEY = "V7q2-Lm9xR4t-Zb8nKc3-Jw6yPd1sHf5Ug0"


def _settings(environment: str, key: str | None, **extra) -> SimpleNamespace:
    return SimpleNamespace(
        environment=environment,
        credential_vault_key=key,
        **extra,
    )


class TestProductionRefusal:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (None, CredentialVaultKeyStrength.missing),
            ("", CredentialVaultKeyStrength.missing),
            (SHIPPED_PLACEHOLDER, CredentialVaultKeyStrength.placeholder),
            ("replace-me-with-a-real-key-000000000", CredentialVaultKeyStrength.placeholder),
            (WEAK_KEY, CredentialVaultKeyStrength.weak),
            ("a" * 40, CredentialVaultKeyStrength.weak),
        ],
    )
    def test_production_refuses_unsafe_keys(self, key, expected):
        with pytest.raises(SecretProtectionConfigError) as excinfo:
            validate_secret_protection_config(_settings("production", key))

        error = excinfo.value
        assert error.variable == CREDENTIAL_VAULT_KEY_VARIABLE
        assert error.strength is expected
        assert error.environment == "production"
        # The message names the variable and explains the fix.
        message = str(error)
        assert CREDENTIAL_VAULT_KEY_VARIABLE in message
        assert "Production startup" in message
        # The key value itself must never appear in the message.
        if key:
            assert key not in message

    def test_production_accepts_safe_key(self):
        strength = validate_secret_protection_config(
            _settings("production", SAFE_KEY)
        )
        assert strength is CredentialVaultKeyStrength.safe

    def test_refusal_logs_value_free_event(self, caplog):
        with caplog.at_level(logging.ERROR):
            with pytest.raises(SecretProtectionConfigError):
                validate_secret_protection_config(
                    _settings("production", SHIPPED_PLACEHOLDER)
                )
        records = [record for record in caplog.records if EVENT_REFUSED in record.message]
        assert records, "expected a value-free refusal log event"
        assert SHIPPED_PLACEHOLDER not in caplog.text


class TestNonProductionWarning:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (None, CredentialVaultKeyStrength.missing),
            (SHIPPED_PLACEHOLDER, CredentialVaultKeyStrength.placeholder),
            (WEAK_KEY, CredentialVaultKeyStrength.weak),
        ],
    )
    @pytest.mark.parametrize("environment", ["development", "test"])
    def test_non_production_warns_and_continues(
        self, caplog, key, expected, environment
    ):
        with caplog.at_level(logging.WARNING):
            strength = validate_secret_protection_config(
                _settings(environment, key)
            )

        assert strength is expected
        assert any(EVENT_WARNING in record.message for record in caplog.records)
        assert CREDENTIAL_VAULT_KEY_VARIABLE in caplog.text
        if key:
            assert key not in caplog.text

    def test_non_production_safe_key_does_not_warn(self, caplog):
        with caplog.at_level(logging.WARNING):
            strength = validate_secret_protection_config(
                _settings("development", SAFE_KEY)
            )
        assert strength is CredentialVaultKeyStrength.safe
        assert not any(EVENT_WARNING in record.message for record in caplog.records)

    def test_warn_once_suppresses_repeat_warnings(self, caplog):
        settings = _settings("development", SHIPPED_PLACEHOLDER)
        validate_secret_protection_config(settings, warn_once=True)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            validate_secret_protection_config(settings, warn_once=True)
        assert not any(EVENT_WARNING in record.message for record in caplog.records)


class TestStartupWiring:
    def test_validation_does_not_exit_and_is_importable(self):
        """The validator raises/returns; it never terminates the process."""
        assert callable(validate_secret_protection_config)
        # Sanity: an unsafe production key raises the typed error, not SystemExit.
        with pytest.raises(SecretProtectionConfigError):
            validate_secret_protection_config(_settings("production", None))

    def test_create_app_aborts_before_serving_on_unsafe_production_key(
        self, monkeypatch
    ):
        """S41/S43 — the app factory refuses production startup with no key.

        The refusal happens as the very first statement of ``create_app``, so
        no telemetry, middleware, routes, or key operation runs first.
        """
        import app.main as main_module

        monkeypatch.setattr(
            main_module,
            "settings",
            SimpleNamespace(
                environment="production",
                credential_vault_key=SHIPPED_PLACEHOLDER,
            ),
        )
        monkeypatch.setattr(main_module, "_SECRET_PROTECTION_VALIDATED", False)

        with pytest.raises(SecretProtectionConfigError) as excinfo:
            main_module.create_app()

        assert excinfo.value.variable == CREDENTIAL_VAULT_KEY_VARIABLE
        assert SHIPPED_PLACEHOLDER not in str(excinfo.value)


class TestUnloadableKey:
    """S43 — a well-classified but structurally unusable key is fatal in prod."""

    def test_production_refuses_a_key_that_cannot_load(self, monkeypatch):
        import app.core.startup_validation as startup_validation

        def _boom(_settings):
            raise ValueError("bad key identifier")

        monkeypatch.setattr(startup_validation, "_check_key_loads", _boom)

        with pytest.raises(SecretProtectionConfigError) as excinfo:
            validate_secret_protection_config(_settings("production", SAFE_KEY))

        assert excinfo.value.variable == CREDENTIAL_VAULT_KEY_VARIABLE
        assert SAFE_KEY not in str(excinfo.value)

    def test_non_production_warns_when_key_cannot_load(
        self, monkeypatch, caplog
    ):
        import app.core.startup_validation as startup_validation

        def _boom(_settings):
            raise ValueError("bad key identifier")

        monkeypatch.setattr(startup_validation, "_check_key_loads", _boom)

        with caplog.at_level(logging.WARNING):
            strength = validate_secret_protection_config(
                _settings("development", SAFE_KEY)
            )

        assert strength is CredentialVaultKeyStrength.safe
        assert any(EVENT_WARNING in record.message for record in caplog.records)
        assert SAFE_KEY not in caplog.text
