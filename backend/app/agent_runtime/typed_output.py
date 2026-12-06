"""Shared typed-output persistence for completed result envelopes.

Both execution paths must record the typed output the same way:

* the LLM path (:class:`AgentRuntimeExecutor`) — after the loop returns the
  envelope;
* the sandboxed-script path (``scripts/dispatch``) — after the script's result
  is wrapped into an envelope (a script path used to skip this, leaving the
  Result tab with no typed record and only the raw envelope to show).

Command runs (``optimize-and-verify``) are NOT business executions: their final
message is an operator status report, so it is never validated against — nor
persisted as — the agent's business output contract.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from app.schemas.result_envelope import (
    DeclaredResultType,
    EnvelopeFieldError,
    EnvelopeValidationStatus,
)

logger = logging.getLogger(__name__)


def raw_output_for_failed_validation(payload: Any) -> str:
    """Return the raw-output fallback for a typed result that failed validation.

    A plain-text result is wrapped as ``{"value": text}`` for schema
    validation. Keep the text itself so the Result tab can render the real
    message (e.g. an optimization summary) instead of a Python dict repr.
    """
    if (
        isinstance(payload, dict)
        and list(payload.keys()) == ["value"]
        and isinstance(payload["value"], str)
    ):
        return payload["value"]
    return str(payload)


async def persist_typed_output_from_envelope(
    *,
    envelope: Any,
    session_id: Any,
    agent_type_id: Any,
    data_client: Any,
    is_command: bool = False,
    fallback_data_type_id: Any = None,
) -> None:
    """Validate and persist the typed output record described by ``envelope``.

    The verdict and the typed-output link are written back onto the envelope
    (``validation_status``, ``contract.errors``, ``contract.raw_payload``,
    ``contract.typed_output_id``). Business fields are never copied to the
    payload's top level — the completion payload IS the envelope.
    """
    if is_command:
        envelope.validation_status = EnvelopeValidationStatus.not_applicable
        return

    contract = getattr(envelope, "contract", None)
    output_data_type_id = (
        getattr(contract, "data_type_id", None) or fallback_data_type_id
    )
    if not output_data_type_id:
        return
    if envelope.result_type is not DeclaredResultType.typed:
        return
    if not isinstance(envelope.result, dict):
        logger.warning(
            "Typed contract for session %s but the envelope result is not a "
            "JSON object — skipping typed persistence",
            session_id,
        )
        return

    try:
        data_type_id = uuid.UUID(str(output_data_type_id))

        # Step 1: validate the typed field dict against the output data type.
        validation_result = await data_client.validate_typed_output(
            data_type_id=data_type_id,
            payload=envelope.result,
        )
        is_valid = bool(validation_result.get("valid", False))
        validation_errors = validation_result.get("errors") or []

        # Step 2: record the verdict on the envelope; keep the raw fallback on
        # validation failure so the result stays renderable.
        raw_output: str | None = None
        if is_valid:
            envelope.validation_status = EnvelopeValidationStatus.valid
        else:
            envelope.validation_status = EnvelopeValidationStatus.validation_error
            raw_output = raw_output_for_failed_validation(envelope.result)
            envelope.contract.raw_payload = raw_output
            envelope.contract.errors = [
                EnvelopeFieldError(
                    field=str(err.get("field", "unknown")),
                    message=str(err.get("message", "does not match the contract")),
                )
                for err in validation_errors
                if isinstance(err, dict)
            ]

        # Step 3: persist the typed output record (even on validation failure —
        # the raw fallback is stored on the record).
        typed_response = await data_client.persist_typed_output(
            data_type_id=data_type_id,
            agent_type_id=uuid.UUID(str(agent_type_id)),
            session_id=uuid.UUID(str(session_id)),
            field_values=envelope.result if is_valid else None,
            validation_status="valid" if is_valid else "validation_error",
            raw_output=raw_output,
        )
        typed_output_id = (
            typed_response.get("id") if isinstance(typed_response, dict) else None
        )
        if typed_output_id:
            try:
                envelope.contract.typed_output_id = uuid.UUID(str(typed_output_id))
            except (TypeError, ValueError):
                logger.warning(
                    "Invalid typed output id for session %s: %s",
                    session_id,
                    typed_output_id,
                )

        logger.info(
            "Typed output for session %s: valid=%s output_id=%s",
            session_id,
            is_valid,
            typed_output_id,
        )
    except Exception as exc:  # noqa: BLE001 — never block completion
        logger.warning(
            "Typed output persistence failed for session %s: %s — "
            "continuing with envelope completion",
            session_id,
            exc,
        )
