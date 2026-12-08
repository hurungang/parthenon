"""Log and error-string redaction for secret material.

Master keys, data keys, envelope ciphertext, legacy ciphertext, provider
API keys, OAuth client secrets and bearer tokens must never reach a log
line, an error message, or an audit payload. This module removes them while
**keeping the operational context** (tenant id, location, key generation,
HTTP status, record id) so a redacted failure is still diagnosable.

Two layers are provided:

:func:`redact_secrets` / :func:`redact_text`
    Pure helpers that redact a string, a mapping (by key), a sequence, or an
    exception. Safe to call from any failure path.
:class:`SecretRedactionFilter`
    A :class:`logging.Filter` that redacts every record's formatted message
    and exception text. Attach it to a logger (or the root handlers) once.

Redaction is deliberately targeted:

* ``phnv1$...`` envelopes and ``phnwk1$...`` wrapped keys are replaced
  wholesale — a ciphertext value is still a secret.
* key/value pairs whose key is credential-shaped (``api_key``,
  ``client_secret``, ``token``, ``password``, ``authorization``, …) are
  redacted **in place**, preserving the key name for context.
* ``Bearer <token>`` / ``Basic <credentials>`` header values are redacted.

A whole message is never replaced: the surrounding operational text stays.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.api_masking import is_secret_key

#: Replacement marker. Deliberately fixed so leak tests can assert absence of
#: the original value and presence of a recognisable redaction.
REDACTED = "[REDACTED]"

#: ``phnv1$...`` / ``phnwk1$...`` protected material (envelopes, wrapped keys).
_PROTECTED_MATERIAL_RE = re.compile(
    r"\bphn(?:v1|wk1)\$[^\s\"',;)\]}]+", re.IGNORECASE
)

#: key: value / key=value pairs whose key names a credential.
_KEY_VALUE_RE = re.compile(
    r"""(?P<prefix>
        ["']?
        (?:
            api[_-]?key | apikey | client[_-]?secret | access[_-]?token |
            refresh[_-]?token | id[_-]?token | password | passwd |
            authorization | secret | token | credentials? |
            encrypted_[a-z0-9_]+
        )
        ["']?
        \s*[:=]\s*
    )
    (?P<value>["'][^"']*["']|[^\s,;&}\]]+)""",
    re.IGNORECASE | re.VERBOSE,
)

#: HTTP authorization header values. Case-sensitive: ``Bearer``/``Basic``
#: are the header schemes — a lowercase word "token" in prose must not be
#: mistaken for one.
_BEARER_RE = re.compile(
    r"(?P<prefix>\b(?:Bearer|Basic|Token)\s+)(?P<value>[A-Za-z0-9._~+/=\-]+)"
)


def redact_text(text: Any) -> str:
    """Redact secret material from a free-form string.

    Operational context around the secret is preserved. Non-string input is
    stringified first (never raises).
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    redacted = _PROTECTED_MATERIAL_RE.sub(REDACTED, text)
    # Authorization schemes first, so ``Authorization: Bearer <token>`` is
    # handled as a header value rather than as a generic key/value pair.
    redacted = _BEARER_RE.sub(
        lambda match: f"{match.group('prefix')}{REDACTED}", redacted
    )
    redacted = _KEY_VALUE_RE.sub(
        lambda match: f"{match.group('prefix')}{REDACTED}", redacted
    )
    return redacted


def redact_secrets(value: Any) -> Any:
    """Redact secret material from a string, mapping, sequence, or exception.

    Mapping keys that name a credential get :data:`REDACTED` as their value;
    all other keys are recursed into. Strings are passed through
    :func:`redact_text`. Exceptions are converted to a redacted string.
    """
    if isinstance(value, BaseException):
        return redact_text(str(value))
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        redacted: dict[Any, Any] = {}
        for key, item in value.items():
            if is_secret_key(key):
                redacted[key] = REDACTED
            else:
                redacted[key] = redact_secrets(item)
        return redacted
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets(item) for item in value)
    return value


class SecretRedactionFilter(logging.Filter):
    """Redact secret material from every log record.

    The record's formatted message and (if present) exception text are
    rewritten before any handler emits them. Attaching this filter to the
    root handlers is sufficient for the whole process::

        for handler in logging.getLogger().handlers:
            handler.addFilter(SecretRedactionFilter())
    """

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive
            message = str(record.msg)
        record.msg = redact_text(message)
        record.args = ()

        if record.exc_info and not record.exc_text:
            try:
                record.exc_text = redact_text(
                    logging.Formatter().formatException(record.exc_info)
                )
            except Exception:  # pragma: no cover - defensive
                record.exc_text = REDACTED
        elif record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


def attach_redaction_filter(logger: logging.Logger | None = None) -> None:
    """Attach a :class:`SecretRedactionFilter` to *logger* (or the root logger).

    Idempotent: a logger that already carries the filter is left untouched.
    Filters are added to the logger's handlers when they exist, and to the
    logger itself otherwise.
    """
    target = logger or logging.getLogger()
    if any(isinstance(item, SecretRedactionFilter) for item in target.filters):
        return
    if target.handlers:
        for handler in target.handlers:
            if not any(
                isinstance(item, SecretRedactionFilter)
                for item in handler.filters
            ):
                handler.addFilter(SecretRedactionFilter())
        return
    target.addFilter(SecretRedactionFilter())
