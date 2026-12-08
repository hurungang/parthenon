"""Unit tests for the log redaction helper and the secret-leak guard (5.6/5.7).

The tests prove that:
* envelopes and wrapped keys are removed from free text;
* credential-shaped key/value pairs are redacted while the key name and the
  surrounding operational context survive;
* the logging filter redacts formatted records and exception text;
* a known sentinel secret never reaches a captured log record or an audit
  payload on the decrypt-failure and OAuth-failure paths.
"""
from __future__ import annotations

import logging
import uuid
from unittest.mock import patch

import pytest

from app.core.log_redaction import (
    REDACTED,
    SecretRedactionFilter,
    attach_redaction_filter,
    redact_secrets,
    redact_text,
)
from app.core.secret_envelope import SecretCorruptionError

SENTINEL = "sk-sentinel-super-secret-value-9137"


class TestRedactText:
    def test_envelope_is_removed_but_context_kept(self):
        text = (
            "decrypt failed tenant=abc location=model_configs.encrypted_api_key "
            "value=phnv1$p$1$primary$QUJDREVGR0hJSktMTU5PUA"
        )
        redacted = redact_text(text)
        assert "phnv1$" not in redacted
        assert "tenant=abc" in redacted
        assert "location=model_configs.encrypted_api_key" in redacted
        assert REDACTED in redacted

    def test_wrapped_key_is_removed(self):
        text = "wrapped phnwk1$primary$QUJDREVGR0hJSktMTU5PUA for rotation"
        redacted = redact_text(text)
        assert "phnwk1$" not in redacted
        assert "rotation" in redacted

    def test_key_value_pairs_are_redacted(self):
        text = (
            'provider error: {"error":"invalid_grant",'
            f'"client_secret":"{SENTINEL}","api_key":"{SENTINEL}"}}'
        )
        redacted = redact_text(text)
        assert SENTINEL not in redacted
        assert "client_secret" in redacted
        assert "api_key" in redacted
        assert "invalid_grant" in redacted

    def test_bearer_header_is_redacted(self):
        redacted = redact_text(f"Authorization: Bearer {SENTINEL}")
        assert SENTINEL not in redacted
        assert "Authorization" in redacted

    def test_non_secret_text_is_unchanged(self):
        text = (
            "tenant=abc location=model_configs.encrypted_api_key "
            "generation=primary status=ok"
        )
        assert redact_text(text) == text


class TestRedactStructure:
    def test_mapping_secret_values_are_redacted(self):
        payload = {
            "location": "oauth",
            "client_secret": SENTINEL,
            "nested": {"access_token": SENTINEL, "tenant": "t1"},
        }
        redacted = redact_secrets(payload)
        assert redacted["client_secret"] == REDACTED
        assert redacted["nested"]["access_token"] == REDACTED
        assert redacted["nested"]["tenant"] == "t1"
        assert redacted["location"] == "oauth"

    def test_exception_is_redacted_to_string(self):
        out = redact_secrets(
            SecretCorruptionError(f'api_key="{SENTINEL}" for model config')
        )
        assert isinstance(out, str)
        assert SENTINEL not in out
        assert "model config" in out


class TestSecretRedactionFilter:
    def test_filter_redacts_record_message(self):
        record = logging.LogRecord(
            "test", logging.ERROR, __file__, 1,
            'token exchange failed: {"refresh_token": "%s"}',
            (SENTINEL,), None,
        )
        assert SecretRedactionFilter().filter(record) is True
        formatted = logging.Formatter("%(message)s").format(record)
        assert SENTINEL not in formatted
        assert REDACTED in formatted
        assert "token exchange failed" in formatted

    def test_filter_redacts_exception_text(self):
        try:
            raise RuntimeError(f'client_secret="{SENTINEL}"')
        except RuntimeError:
            import sys

            record = logging.LogRecord(
                "test", logging.ERROR, __file__, 1,
                "operation failed", (), sys.exc_info(),
            )
        SecretRedactionFilter().filter(record)
        formatted = logging.Formatter(
            "%(message)s\n%(exc_text)s"
        ).format(record)
        assert SENTINEL not in formatted

    def test_attach_is_idempotent(self):
        logger = logging.getLogger("redaction-test-idempotent")
        logger.handlers = [logging.StreamHandler()]
        attach_redaction_filter(logger)
        attach_redaction_filter(logger)
        handler = logger.handlers[0]
        assert (
            sum(isinstance(f, SecretRedactionFilter) for f in handler.filters)
            == 1
        )


# ---------------------------------------------------------------------------
# Leak tests through the real failure paths
# ---------------------------------------------------------------------------


class TestDecryptFailureLeak:
    async def test_model_config_decrypt_failure_logs_no_secret(
        self, db_session, caplog
    ):
        from app.db.models.agents import ModelConfig, ModelProvider
        from app.services.agents.model_config_service import ModelConfigService

        config_id = uuid.uuid4()
        config = ModelConfig(
            id=config_id,
            tenant_id=None,
            display_name=f"leak-{uuid.uuid4().hex[:6]}",
            provider_type=ModelProvider.openai,
            api_base_url="https://api.openai.com/v1",
            encrypted_api_key="phnv1$p$1$primary$broken",
            enabled_models=[],
        )
        db_session.add(config)
        await db_session.flush()

        async def _boom(*args, **kwargs):
            raise SecretCorruptionError(f'"api_key": "{SENTINEL}"')

        with patch(
            "app.core.credential_vault.CredentialVault.decrypt_scoped",
            new=_boom,
        ):
            with caplog.at_level(logging.WARNING):
                await ModelConfigService().list_models_for_config(
                    config_id, db_session
                )

        assert SENTINEL not in caplog.text
        assert "Failed to decrypt credentials" in caplog.text


class TestAuditLeak:
    async def test_tenant_audit_detail_never_stores_secret(self, db_session):
        from app.db.models.tenant_audit_event import (
            TenantAuditActorType,
            TenantAuditEventType,
        )
        from app.services.tenancy.tenant_audit_service import TenantAuditService

        event = await TenantAuditService().record(
            db_session,
            TenantAuditEventType.tenant_created,
            actor_type=TenantAuditActorType.system,
            target_resource="tenant:leak-test",
            detail={
                "client_secret": SENTINEL,
                "nested": {"api_key": SENTINEL},
                "operation": "rotate",
            },
        )
        assert event.detail["client_secret"] == REDACTED
        assert event.detail["nested"]["api_key"] == REDACTED
        assert event.detail["operation"] == "rotate"
        assert SENTINEL not in str(event.detail)
